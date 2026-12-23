from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tupai.config import McpServer
from tupai.mcp import McpClient, McpError
from tupai.scripted import Step

SERVER = str(Path(__file__).with_name("mcp_server.py"))


def server(era: str) -> McpServer:
    return McpServer((sys.executable, SERVER, era), {"FROM_CONFIG": "1"})


@pytest.fixture(params=["modern", "legacy"])
def client(request, tmp_path: Path):
    client = McpClient("demo", server(request.param), tmp_path)
    yield client
    client.close()
    assert client._process.returncode is not None


def test_lists_and_calls_tools(client: McpClient):
    tools = {tool.name: tool for tool in client.tools()}
    assert list(tools) == ["mcp__demo__crash", "mcp__demo__env", "mcp__demo__shout"]
    action = tools["mcp__demo__shout"].prepare({"text": "hi"})
    assert action.request.title == 'demo.shout {"text": "hi"}'
    assert action.request.kind == "mcp"
    assert action.run().text == "HI"
    failed = tools["mcp__demo__shout"].prepare({"text": ""}).run()
    assert (failed.ok, failed.text) == (False, "nothing to shout")


def test_servers_get_their_own_settings_but_not_your_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    monkeypatch.setenv("MALIBU_API_KEY", "secret")
    client = McpClient("demo", server("modern"), tmp_path)
    names = {tool.name: tool for tool in client.tools()}["mcp__demo__env"].prepare({}).run().text
    client.close()
    assert '"FROM_CONFIG"' in names
    assert "MALIBU_API_KEY" not in names


def test_a_crashed_server_is_an_error_not_a_hang(client: McpClient):
    crash = client.tools()[0]
    for _ in range(2):
        with pytest.raises(McpError, match="stopped"):
            crash.prepare({}).run()


def test_servers_that_cannot_work_are_reported(tmp_path: Path):
    with pytest.raises(McpError, match="did not start"):
        McpClient("x", McpServer(("/no/such/program",)), tmp_path)
    with pytest.raises(McpError, match="only speaks 2099-01-01"):
        McpClient("x", server("future"), tmp_path)


def test_the_agent_can_use_them(start):
    call = ("mcp__demo__shout", {"text": "it works"})
    servers = {"demo": server("legacy"), "gone": McpServer(("/no/such/program",))}
    h = start([Step(calls=[call]), Step("ok")], mcp=servers)
    h.run()
    h.app.close()
    assert h.results() == ["IT WORKS"]
    assert "gone did not start" in h.of("notice")[0]["text"]
    sent = [tool["function"]["name"] for tool in h.api.requests[0]["tools"]]
    assert sent[-3:] == ["mcp__demo__crash", "mcp__demo__env", "mcp__demo__shout"]


def test_they_need_approval(start):
    call = ("mcp__demo__shout", {"text": "x"})
    h = start([Step(calls=[call]), Step("ok")], mcp={"demo": server("modern")}, mode="edit")
    h.run()
    h.app.close()
    assert h.results()[0].startswith("Not run")
