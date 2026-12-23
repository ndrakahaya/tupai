"""A local OpenAI-compatible server that replays written replies. No model is involved.

It drives `tupai demo` and the test suite, so both exercise the real HTTP client. It also
counts prompt tokens the way a prefix cache does: whatever a request shares with the one
before it, from the first byte on, is reported as cached.
"""

from __future__ import annotations

import json
import os.path
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any

CACHE_BLOCK = 64


@dataclass(slots=True)
class Step:
    """One scripted reply."""

    text: str = ""
    calls: list[tuple[str, Any]] = field(default_factory=list)
    thinking: str = ""
    finish: str = ""
    status: int = 200
    error: dict[str, Any] | None = None
    headers: dict[str, str] = field(default_factory=dict)
    cut: bool = False  # drop the connection halfway


Script = Callable[[dict[str, Any]], Step]


class ScriptedApi:
    def __init__(self, script: Script | Iterable[Step], *, delay: float = 0.0) -> None:
        if not callable(script):
            steps = iter(script)
            script = lambda request: next(steps)  # noqa: E731
        self.script = script
        self.delay = delay
        self.requests: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.models: list[dict[str, Any]] = [
            {"id": "scripted", "capabilities": {"tools": True, "context_length": 128_000}}
        ]
        self.rates: dict[str, Any] = {}
        self._previous = ""
        self._calls = 0
        api = self

        class Handler(_Handler):
            owner = api

        self._server = LocalServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def __enter__(self) -> ScriptedApi:
        threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

    def usage(self, request: dict[str, Any], step: Step) -> dict[str, Any]:
        text = json.dumps([request.get("tools"), request["messages"]], ensure_ascii=False)
        shared = len(os.path.commonprefix([text, self._previous]))
        self._previous = text
        cached = shared // 4 // CACHE_BLOCK * CACHE_BLOCK
        written = len(step.text) + len(step.thinking) + len(json.dumps(step.calls))
        return {
            "prompt_tokens": len(text) // 4,
            "completion_tokens": written // 4,
            "prompt_tokens_details": {"cached_tokens": cached},
        }

    def call_id(self) -> str:
        self._calls += 1
        return f"call_{self._calls:032x}"


class LocalServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        # The standard version looks up this machine's name, which can take half a minute on a Mac.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


class _Handler(BaseHTTPRequestHandler):
    owner: ScriptedApi
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        if self.path.startswith("/v1/models"):
            self._json(200, {"object": "list", "data": self.owner.models})
        elif self.path.startswith("/v1/rate-card") and self.owner.rates:
            self._json(200, self.owner.rates)
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.owner.requests.append(request)
        self.owner.headers.append({key.lower(): value for key, value in self.headers.items()})
        try:
            step = self.owner.script(request)
        except StopIteration:
            step = Step(status=500, error={"message": "the script is over", "retryable": False})
        if step.status != 200:
            self._json(step.status, {"error": step.error or {"message": "error"}}, step.headers)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        usage = self.owner.usage(request, step)
        with suppress(BrokenPipeError, ConnectionResetError):  # the client was interrupted
            self._stream(step, usage)

    def _stream(self, step: Step, usage: dict[str, Any]) -> None:
        time.sleep(self.owner.delay * 12)  # a model takes a moment before its first word
        for piece in _pieces(step.thinking, 6):
            self._delta({"reasoning_content": piece})
        for piece in _pieces(step.text, 6):
            self._delta({"content": piece})
        if step.cut:
            return
        for index, (name, arguments) in enumerate(step.calls):
            raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
            head = {"index": index, "id": self.owner.call_id(), "type": "function"}
            self._delta({"tool_calls": [{**head, "function": {"name": name, "arguments": ""}}]})
            for piece in _pieces(raw, 16):
                part = {"index": index, "function": {"arguments": piece}}
                self._delta({"tool_calls": [part]})
        if step.error:
            self._event({"error": step.error})
        else:
            finish = step.finish or ("tool_calls" if step.calls else "stop")
            choice = {"index": 0, "delta": {}, "finish_reason": finish}
            self._event({"choices": [choice]})
            self._event({"choices": [], "usage": usage})
        self._chunk(b"data: [DONE]\n\n")
        self._chunk(b"")

    def _delta(self, delta: dict[str, Any]) -> None:
        self._event({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
        if self.owner.delay:
            time.sleep(self.owner.delay)

    def _event(self, data: dict[str, Any]) -> None:
        # Networks split events wherever they like, so this one always does.
        event = f"data: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
        middle = len(event) // 2
        self._chunk(event[:middle])
        self._chunk(event[middle:])

    def _chunk(self, data: bytes) -> None:
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
        self.wfile.flush()

    def _json(self, status: int, data: Any, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


def _pieces(text: str, size: int) -> Iterable[str]:
    return (text[at : at + size] for at in range(0, len(text), size))
