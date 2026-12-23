"""A small MCP server for the tests. Run with `modern` or `legacy` as its argument."""

from __future__ import annotations

import json
import os
import sys

ERA = sys.argv[1]
TOOLS = [
    {
        "name": "shout",
        "description": "Upper-case a text.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {"name": "env", "description": "Names of environment variables.", "inputSchema": {}},
    {"name": "crash", "description": "Stop the server.", "inputSchema": {"type": "object"}},
]
ready = ERA == "modern"


def send(message: dict) -> None:
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)


def fail(request: dict, code: int, message: str, data: object = None) -> None:
    send({"id": request["id"], "error": {"code": code, "message": message, "data": data}})


print("this line is not JSON, and some servers print such lines", flush=True)
for line in sys.stdin:
    request = json.loads(line)
    method, params = request.get("method"), request.get("params", {})
    if method == "notifications/initialized":
        ready = True
        send({"id": 900, "method": "ping"})
        send({"id": 901, "method": "roots/list"})
        continue
    if "id" not in request or method is None:
        continue
    if ERA == "future":
        fail(request, -32022, "unsupported version", {"supported": ["2099-01-01"]})
    elif ERA == "modern" and "io.modelcontextprotocol/protocolVersion" not in params["_meta"]:
        fail(request, -32602, "missing _meta")
    elif method == "server/discover" and ERA == "modern":
        send({"id": request["id"], "result": {"supportedVersions": ["2026-07-28"]}})
    elif method == "initialize" and ERA == "legacy":
        send({"id": request["id"], "result": {"protocolVersion": params["protocolVersion"]}})
    elif not ready:
        fail(request, -32601, "method not found")
    elif method == "tools/list" and "cursor" not in params:
        send({"id": request["id"], "result": {"tools": TOOLS[:1], "nextCursor": "2"}})
    elif method == "tools/list":
        send({"id": request["id"], "result": {"tools": TOOLS[1:]}})
    elif method == "tools/call":
        name, arguments = params["name"], params["arguments"]
        if name == "crash":
            sys.exit(1)
        if name == "shout" and not arguments["text"]:
            content = {"content": [{"type": "text", "text": "nothing to shout"}], "isError": True}
        elif name == "shout":
            content = {"content": [{"type": "text", "text": arguments["text"].upper()}]}
        else:
            content = {"structuredContent": sorted(os.environ)}
        send({"method": "notifications/message", "params": {"level": "info"}})
        send({"id": request["id"], "result": content})
    else:
        fail(request, -32601, "method not found")
