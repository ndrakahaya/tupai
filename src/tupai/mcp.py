"""A client for MCP servers over stdio.

It speaks the stateless protocol of 2026-07-28 and falls back to the `initialize` handshake
that earlier servers need. Servers are configured in the user's own settings, never by a
project, because starting one runs a program.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from . import __version__
from .config import McpServer
from .credentials import clean_env
from .errors import ToolError
from .policy import Request
from .tools import Action, Result, Tool

MODERN, LEGACY = "2026-07-28", "2025-06-18"
CLIENT = {"name": "tupai", "version": __version__}
PROBE_TIMEOUT, START_TIMEOUT, CALL_TIMEOUT = 10.0, 60.0, 300.0
_META = {
    "io.modelcontextprotocol/protocolVersion": MODERN,
    "io.modelcontextprotocol/clientCapabilities": {},
    "io.modelcontextprotocol/clientInfo": CLIENT,
}


class McpError(ToolError):
    def __init__(self, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.data = data


class McpClient:
    def __init__(self, name: str, server: McpServer, cwd: Path) -> None:
        self.name = name
        self._modern = False
        self._next_id = 0
        self._inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        try:
            self._process = subprocess.Popen(
                server.command,
                cwd=cwd,
                env={**clean_env(os.environ), **server.env},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as err:
            raise McpError(f"MCP server {name} did not start: {err}") from None
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self._handshake()
        except McpError:
            self.close()
            raise

    def tools(self) -> list[Tool]:
        listed: list[dict[str, Any]] = []
        cursor = None
        while True:
            page = self._request("tools/list", {"cursor": cursor} if cursor else {}, START_TIMEOUT)
            listed += page.get("tools") or []
            cursor = page.get("nextCursor")
            if not cursor:
                break
        # A stable order keeps the start of every request identical, so it stays cached.
        return [self._tool(entry) for entry in sorted(listed, key=lambda entry: entry["name"])]

    def close(self) -> None:
        """End of input is the polite way to stop a server. Signals follow if it lingers."""
        if self._process.stdin:
            with suppress(OSError):
                self._process.stdin.close()
        for escalate in (self._process.terminate, self._process.kill):
            with suppress(subprocess.TimeoutExpired):
                self._process.wait(2)
                return
            escalate()
        self._process.wait()

    def _handshake(self) -> None:
        self._modern = True
        try:
            found = self._request("server/discover", {}, PROBE_TIMEOUT)
            supported = found.get("supportedVersions") or [MODERN]
        except McpError as err:
            supported = err.data.get("supported") if isinstance(err.data, dict) else None
        if supported:
            if MODERN not in supported:
                raise McpError(f"MCP server {self.name} only speaks {', '.join(supported)}")
            return
        self._modern = False
        hello = {"protocolVersion": LEGACY, "capabilities": {}, "clientInfo": CLIENT}
        self._request("initialize", hello, START_TIMEOUT)
        self._send({"method": "notifications/initialized"})

    def _tool(self, entry: dict[str, Any]) -> Tool:
        remote = str(entry["name"])
        name = re.sub(r"[^A-Za-z0-9_-]", "_", f"mcp__{self.name}__{remote}")[:64]
        schema = entry.get("inputSchema") or {"type": "object", "properties": {}}

        def prepare(arguments: dict[str, Any]) -> Action:
            shown = json.dumps(arguments, ensure_ascii=False) if arguments else ""
            title = f"{self.name}.{remote} {shown}".strip()

            def run() -> Result:
                params = {"name": remote, "arguments": arguments}
                reply = self._request("tools/call", params, CALL_TIMEOUT)
                failed = bool(reply.get("isError"))
                return Result(_content(reply), ok=not failed, note="error" if failed else "ok")

            return Action(name, Request("mcp", title, key=name), run)

        return Tool(name, str(entry.get("description") or remote)[:2_000], schema, prepare)

    def _request(self, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        if self._modern:
            params = {**params, "_meta": _META}
        self._send({"id": request_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                message = self._inbox.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                cancelled = {"requestId": request_id}
                self._send({"method": "notifications/cancelled", "params": cancelled})
                raise McpError(f"MCP server {self.name} did not answer {method}") from None
            if message is None:
                self._inbox.put(None)
                raise McpError(f"MCP server {self.name} stopped")
            if "method" in message:
                self._decline(message)
            elif message.get("id") == request_id:
                if error := message.get("error"):
                    raise McpError(f"{self.name}: {error.get('message')}", error.get("data"))
                result = message.get("result")
                return result if isinstance(result, dict) else {}

    def _decline(self, message: dict[str, Any]) -> None:
        """Older servers may send requests of their own. Answer pings, turn down the rest."""
        if "id" not in message:
            return
        if message["method"] == "ping":
            self._send({"id": message["id"], "result": {}})
        else:
            error = {"code": -32601, "message": "not supported by this client"}
            self._send({"id": message["id"], "error": error})

    def _send(self, message: dict[str, Any]) -> None:
        line = json.dumps({"jsonrpc": "2.0", **message}, separators=(",", ":")) + "\n"
        try:
            assert self._process.stdin
            self._process.stdin.write(line.encode())
            self._process.stdin.flush()
        except (OSError, ValueError):
            raise McpError(f"MCP server {self.name} stopped") from None

    def _read(self) -> None:
        assert self._process.stdout
        for line in self._process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue  # some servers log to stdout, though they should not
            if isinstance(message, dict):
                self._inbox.put(message)
        self._inbox.put(None)


def _content(reply: dict[str, Any]) -> str:
    parts = []
    for part in reply.get("content") or ():
        if part.get("type") == "text":
            parts.append(str(part.get("text", "")))
        elif part.get("type") == "resource" and "text" in part.get("resource", {}):
            parts.append(str(part["resource"]["text"]))
        else:
            parts.append(f"[{part.get('type')} left out]")
    if not parts and reply.get("structuredContent") is not None:
        parts.append(json.dumps(reply["structuredContent"], ensure_ascii=False))
    return "\n".join(parts) or "[no content]"
