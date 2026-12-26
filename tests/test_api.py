from __future__ import annotations

import http.server
import json
import threading
import time
from typing import Any

import pytest

from tupai.api import ApiError, ChatClient, Reply, ToolCall, Usage, _Assembler, advice
from tupai.providers import PRESETS, Provider
from tupai.scripted import LocalServer, ScriptedApi, Step

BODY: dict[str, Any] = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}


def client(api: ScriptedApi, waits: list[float] | None = None, **options: Any) -> ChatClient:
    provider = Provider("test", api.base_url, conversation_header="X-Conversation")
    sleep = (lambda s: None) if waits is None else waits.append
    return ChatClient(provider, "secret-key", sleep=sleep, **options)


def test_streams_text_reasoning_and_parallel_calls():
    step = Step(
        text="On it.",
        thinking="Two files, so two reads.",
        calls=[("read_file", {"path": "a"}), ("read_file", {"path": "ü 漢字"})],
    )
    seen: list[str] = []
    with ScriptedApi([step]) as api:
        reply = client(api).stream(BODY, on_delta=lambda kind, text: seen.append(kind))
    assert reply.content == "On it."
    assert reply.reasoning == "Two files, so two reads."
    assert [call.name for call in reply.tool_calls] == ["read_file", "read_file"]
    assert json.loads(reply.tool_calls[1].arguments) == {"path": "ü 漢字"}
    assert reply.finish_reason == "tool_calls"
    assert reply.usage.completion > 0
    assert set(seen) == {"text", "thinking", "tool"}


def test_text_arrives_while_the_model_is_still_writing():
    started, arrivals = time.monotonic(), []
    with ScriptedApi([Step(text="word " * 60)], delay=0.01) as api:
        client(api).stream(BODY, on_delta=lambda kind, text: arrivals.append(time.monotonic()))
    whole = time.monotonic() - started
    assert len(arrivals) == 50
    assert arrivals[0] - started < whole / 2


def test_sends_key_user_agent_and_conversation_tag():
    with ScriptedApi([Step(text="ok")]) as api:
        client(api).stream(BODY, conversation="tupai-1")
        headers = api.headers[0]
    assert headers["authorization"] == "Bearer secret-key"
    assert headers["x-conversation"] == "tupai-1"
    assert headers["user-agent"].startswith("tupai/")


def test_retries_a_busy_provider_and_honours_retry_after():
    busy = Step(status=429, error={"message": "slow down"}, headers={"Retry-After": "7"})
    waits: list[float] = []
    with ScriptedApi([busy, Step(status=503), Step(text="ok")]) as api:
        reply = client(api, waits).stream(BODY)
    assert reply.content == "ok"
    assert waits[0] == 7
    assert 1 <= waits[1] <= 2


@pytest.mark.parametrize(
    "step",
    [
        Step(status=401, error={"message": "bad key"}),
        Step(status=402, error={"message": "insufficient balance"}),
        Step(status=503, error={"message": "paused", "retryable": False}),
        Step(status=429, error={"message": "daily quota"}, headers={"Retry-After": "3600"}),
    ],
)
def test_does_not_retry_what_waiting_cannot_fix(step: Step):
    with ScriptedApi([step, Step(text="never")]) as api, pytest.raises(ApiError) as caught:
        client(api).stream(BODY)
    assert caught.value.status == step.status
    assert len(api.requests) == 1


def test_waits_grow_even_if_the_provider_keeps_saying_one_second():
    busy = Step(status=503, error={"message": "at capacity"}, headers={"Retry-After": "1"})
    waits: list[float] = []
    with ScriptedApi([busy] * 7 + [Step(text="ok")]) as api:
        assert client(api, waits).stream(BODY).content == "ok"
    for wait, longest in zip(waits, (1, 2, 4, 8, 16, 30, 30), strict=True):
        assert max(1, longest * 0.6) <= wait <= longest


def test_gives_up_after_the_last_retry():
    with ScriptedApi([Step(status=500)] * 9) as api, pytest.raises(ApiError):
        client(api, retries=2).stream(BODY)
    assert len(api.requests) == 3


def test_a_dropped_stream_is_retried_from_the_start():
    with ScriptedApi([Step(text="half a repl", cut=True), Step(text="whole")]) as api:
        assert client(api).stream(BODY).content == "whole"


def test_a_malformed_tool_call_is_sampled_again_but_never_run():
    broken = Step(
        calls=[("run_command", '{"command": "ls')],
        error={"message": "bad call", "code": "malformed_tool_call", "retryable": False},
    )
    with ScriptedApi([broken, Step(text="fine")]) as api:
        reply = client(api).stream(BODY)
    assert reply.content == "fine"
    assert reply.tool_calls == []


def test_the_local_server_starts_without_asking_the_network_who_it_is(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("socket.getfqdn", lambda name="": pytest.fail("slow lookup"))
    with ScriptedApi([Step(text="ok")]) as api:
        assert client(api).stream(BODY).content == "ok"


def test_unreachable_provider_is_a_network_error():
    provider = Provider("test", "http://127.0.0.1:9")
    with pytest.raises(ApiError) as caught:
        ChatClient(provider, retries=0).stream(BODY)
    assert caught.value.code == "network"
    assert "127.0.0.1:9" in str(caught.value)


def test_never_follows_a_redirect_with_the_key():
    stolen: list[str | None] = []

    class Thief(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            stolen.append(self.headers.get("Authorization"))
            self.send_response(307)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/x")
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = LocalServer(("127.0.0.1", 0), Thief)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    provider = Provider("test", f"http://127.0.0.1:{server.server_address[1]}")
    with pytest.raises(ApiError, match="redirected"):
        ChatClient(provider, "secret-key").stream(BODY)
    server.shutdown()
    assert len(stolen) == 1


def test_refuses_to_send_a_key_over_plain_http():
    with pytest.raises(ValueError, match="plain http"):
        ChatClient(Provider("test", "http://example.com/v1"), "secret-key")
    ChatClient(Provider("test", "http://localhost:11434/v1"), "secret-key")
    ChatClient(Provider("test", "http://example.com/v1"))


def test_tool_calls_without_an_index_are_kept_apart():
    assembler = _Assembler(lambda kind, text: None)
    for part in (
        {"id": "a", "function": {"name": "one", "arguments": '{"x":'}},
        {"function": {"arguments": "1}"}},
        {"id": "b", "function": {"name": "two", "arguments": {"y": 2}}},
    ):
        assembler.feed({"choices": [{"delta": {"tool_calls": [part]}}]})
    assembler.feed({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    assert assembler.finish().tool_calls == [
        ToolCall("a", "one", '{"x":1}'),
        ToolCall("b", "two", '{"y": 2}'),
    ]


def test_usage_tells_reused_tokens_from_discounted_ones():
    openai = {"prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 80}}
    assert Usage.parse(openai) == Usage(100, 0, 80, 80)
    deepseek = {"prompt_tokens": 100, "completion_tokens": 5, "prompt_cache_hit_tokens": 64}
    assert Usage.parse(deepseek) == Usage(100, 5, 64, 64)
    # Malibu reports a prefix it reused at full price separately from the discounted part.
    malibu = {**openai, "cached_prompt_tokens": 0}
    assert Usage.parse(malibu) == Usage(100, 0, 80, 0)
    assert Usage.parse(None) == Usage()


def test_message_keeps_the_reasoning_field_when_the_provider_needs_it():
    reply = Reply(content="hi")
    assert "reasoning_content" not in reply.to_message(echo_reasoning=False)
    assert reply.to_message(echo_reasoning=True)["reasoning_content"] == ""
    call = Reply(tool_calls=[ToolCall("1", "x", "{}")]).to_message(echo_reasoning=False)
    assert call["content"] is None


def test_advice_points_somewhere_useful():
    malibu = PRESETS["malibu"]
    assert "MALIBU_API_KEY" in advice(ApiError("x", status=401), malibu)
    assert "tupai models" in advice(ApiError("x", status=402), malibu)
    assert advice(ApiError("x", status=400), malibu) == ""
