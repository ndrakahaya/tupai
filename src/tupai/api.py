"""Streaming client for OpenAI-compatible chat completions, on the standard library alone."""

from __future__ import annotations

import http.client
import ipaddress
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, NoReturn

from . import __version__
from .providers import Provider

Message = dict[str, Any]
OnDelta = Callable[[str, str], None]
OnRetry = Callable[["ApiError", float], None]

USER_AGENT = f"tupai/{__version__} (+https://github.com/ndrakahaya/tupai)"
RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504, 529})
LONGEST_WAIT = 90.0
MAX_LINE = 8 * 1024 * 1024


class ApiError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status: int = 0,
        code: str = "",
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class Usage:
    prompt: int = 0
    completion: int = 0
    cached: int = 0
    # Providers can reuse a prefix without discounting it, so the two are counted apart.
    cached_billed: int = 0

    @classmethod
    def parse(cls, raw: Any) -> Usage:
        if not isinstance(raw, dict):
            return cls()

        def count(source: Any, key: str) -> int | None:
            value = source.get(key) if isinstance(source, dict) else None
            return value if isinstance(value, int) and value >= 0 else None

        discounted = count(raw, "cached_prompt_tokens")
        reported = [
            count(raw.get("prompt_tokens_details"), "cached_tokens"),
            count(raw, "prompt_cache_hit_tokens"),
            discounted,
        ]
        cached = max((value for value in reported if value is not None), default=0)
        return cls(
            prompt=count(raw, "prompt_tokens") or 0,
            completion=count(raw, "completion_tokens") or 0,
            cached=cached,
            cached_billed=cached if discounted is None else discounted,
        )

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.prompt + other.prompt,
            self.completion + other.completion,
            self.cached + other.cached,
            self.cached_billed + other.cached_billed,
        )


@dataclass(slots=True)
class ToolCall:
    id: str = ""
    name: str = ""
    arguments: str = ""


@dataclass(slots=True)
class Reply:
    content: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""
    usage: Usage = Usage()

    def to_message(self, *, echo_reasoning: bool) -> Message:
        """The assistant message to keep in history, in the shape the API sent it."""
        message: Message = {"role": "assistant", "content": self.content}
        if self.reasoning or echo_reasoning:
            message["reasoning_content"] = self.reasoning
        if self.tool_calls:
            message["content"] = self.content or None
            message["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in self.tool_calls
            ]
        return message


class ChatClient:
    def __init__(
        self,
        provider: Provider,
        api_key: str = "",
        *,
        timeout: float = 180.0,
        retries: int = 8,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.provider = provider
        self.timeout = timeout
        self.retries = retries
        self._api_key = api_key
        self._sleep = sleep
        self._opener = _build_opener(provider.base_url, has_key=bool(api_key))

    def stream(
        self,
        body: dict[str, Any],
        *,
        conversation: str = "",
        on_delta: OnDelta | None = None,
        on_retry: OnRetry | None = None,
    ) -> Reply:
        """Send one chat request and return the assembled reply, retrying what is worth retrying."""
        attempt = 0
        while True:
            try:
                return self._stream_once(body, conversation, on_delta or _ignore)
            except ApiError as err:
                attempt += 1
                wait = self._backoff(err, attempt)
                if wait is None:
                    raise
                if on_retry:
                    on_retry(err, wait)
                self._sleep(wait)

    def get(self, path: str, *, timeout: float = 10.0) -> Any:
        with self._open(path, timeout=timeout) as response:
            try:
                return json.loads(response.read(MAX_LINE))
            except ValueError as err:
                raise ApiError(f"{path} did not return JSON") from err
            except (OSError, http.client.HTTPException) as err:
                raise ApiError(f"{path} was cut off", code="network", retryable=True) from err

    def _stream_once(self, body: dict[str, Any], conversation: str, on_delta: OnDelta) -> Reply:
        headers = {"Accept": "text/event-stream"}
        if conversation and self.provider.conversation_header:
            headers[self.provider.conversation_header] = conversation
        payload = {**body, "stream": True, "stream_options": {"include_usage": True}}
        assembler = _Assembler(on_delta)
        with self._open("/chat/completions", payload, headers) as response:
            try:
                for chunk in _chunks(response):
                    assembler.feed(chunk)
            except (OSError, http.client.HTTPException) as err:
                raise ApiError(
                    "the connection dropped mid-reply", code="network", retryable=True
                ) from err
        return assembler.finish()

    def _backoff(self, err: ApiError, attempt: int) -> float | None:
        # A malformed tool call is a bad sample, not a bad request, so a fresh one can be fine.
        resample = err.code.startswith("malformed_tool_call") and attempt <= 2
        if not (err.retryable or resample) or attempt > self.retries:
            return None
        if err.retry_after is not None and err.retry_after > LONGEST_WAIT:
            return None
        # A provider that keeps saying "in a second" is busier than it thinks, so the wait still
        # grows, and Retry-After only sets the least it can be.
        growing = min(30.0, 2.0 ** (attempt - 1)) * random.uniform(0.6, 1.0)
        return max(err.retry_after or 0.0, growing)

    def _open(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> http.client.HTTPResponse:
        request = urllib.request.Request(self.provider.base_url.rstrip("/") + path)
        request.add_header("User-Agent", USER_AGENT)
        if self._api_key:
            request.add_header("Authorization", f"Bearer {self._api_key}")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        if payload is not None:
            text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            request.data = text.encode("utf-8", "replace")
            request.add_header("Content-Type", "application/json")
        try:
            response: http.client.HTTPResponse = self._opener.open(
                request, timeout=timeout or self.timeout
            )
            return response
        except urllib.error.HTTPError as err:
            raise _from_http(err) from None
        except (OSError, http.client.HTTPException) as err:
            host = urllib.parse.urlsplit(self.provider.base_url).netloc
            reason = getattr(err, "reason", None) or err
            raise ApiError(
                f"cannot reach {host}: {reason}", code="network", retryable=True
            ) from err


class _Assembler:
    """Joins streamed chunks back into one reply."""

    def __init__(self, on_delta: OnDelta) -> None:
        self._on_delta = on_delta
        self._text: list[str] = []
        self._thinking: list[str] = []
        self._calls: dict[int, ToolCall] = {}
        self._finish = ""
        self._usage = Usage()

    def feed(self, chunk: Any) -> None:
        if not isinstance(chunk, dict):
            return
        if chunk.get("error"):
            raise _from_body({"error": chunk["error"]}, status=0, retry_after=None)
        if chunk.get("usage"):
            self._usage = Usage.parse(chunk["usage"])
        for choice in chunk.get("choices") or ():
            delta = choice.get("delta") or choice.get("message") or {}
            if thinking := delta.get("reasoning_content") or delta.get("reasoning"):
                self._thinking.append(str(thinking))
                self._on_delta("thinking", str(thinking))
            if text := _plain(delta.get("content")):
                self._text.append(text)
                self._on_delta("text", text)
            for part in delta.get("tool_calls") or ():
                self._feed_call(part)
            self._finish = choice.get("finish_reason") or self._finish

    def _feed_call(self, part: dict[str, Any]) -> None:
        index = part.get("index")
        if not isinstance(index, int):
            # No index: a part that names a new id opens a call, anything else continues the last.
            known = {call.id for call in self._calls.values()}
            opens = not self._calls or (part.get("id") and part["id"] not in known)
            index = max(self._calls, default=-1) + (1 if opens else 0)
        call = self._calls.setdefault(index, ToolCall())
        function = part.get("function") or {}
        call.id = call.id or str(part.get("id") or "")
        call.name = call.name or str(function.get("name") or "")
        arguments = function.get("arguments")
        if arguments:
            text = arguments if isinstance(arguments, str) else json.dumps(arguments)
            call.arguments += text
            self._on_delta("tool", text)

    def finish(self) -> Reply:
        if not self._finish:
            raise ApiError("the reply ended early", code="network", retryable=True)
        return Reply(
            content="".join(self._text),
            reasoning="".join(self._thinking),
            tool_calls=[self._calls[index] for index in sorted(self._calls)],
            finish_reason=self._finish,
            usage=self._usage,
        )


def _chunks(response: http.client.HTTPResponse) -> Iterator[Any]:
    if "application/json" in (response.headers.get("Content-Type") or ""):
        # The provider ignored `stream`. A whole reply reads the same as one large chunk.
        yield _loads(response.read(MAX_LINE))
        return
    while line := response.readline(MAX_LINE):
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            return
        if data:
            yield _loads(data)


def _loads(data: bytes) -> Any:
    try:
        return json.loads(data)
    except ValueError as err:
        raise ApiError("the provider sent a broken reply", code="network", retryable=True) from err


def _plain(content: Any) -> str:
    if isinstance(content, list):
        return "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return content if isinstance(content, str) else ""


def _from_http(err: urllib.error.HTTPError) -> ApiError:
    try:
        body = json.loads(err.read(64 * 1024))
    except (ValueError, OSError, http.client.HTTPException):
        body = None
    return _from_body(body, status=err.code, retry_after=_seconds(err.headers.get("Retry-After")))


def _from_body(body: Any, *, status: int, retry_after: float | None) -> ApiError:
    detail = body.get("error") if isinstance(body, dict) else None
    if isinstance(detail, str):
        detail = {"message": detail}
    if not isinstance(detail, dict):
        detail = {}
    message = str(detail.get("message") or http.client.responses.get(status) or "unknown error")
    retryable = detail.get("retryable")
    return ApiError(
        message,
        status=status,
        code=str(detail.get("code") or detail.get("type") or ""),
        retryable=retryable if isinstance(retryable, bool) else status in RETRY_STATUS,
        retry_after=retry_after,
    )


def _seconds(value: str | None) -> float | None:
    try:
        return max(0.0, float(value)) if value else None
    except ValueError:
        return None


def _ignore(kind: str, text: str) -> None:
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib re-sends the Authorization header when it follows a redirect. This never follows."""

    def redirect_request(self, *args: Any) -> NoReturn:
        host = urllib.parse.urlsplit(str(args[-1])).netloc
        raise ApiError(f"the provider redirected to {host}; not sending your API key there")


def _build_opener(base_url: str, *, has_key: bool) -> urllib.request.OpenerDirector:
    parts = urllib.parse.urlsplit(base_url)
    local = _is_local(parts.hostname or "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"base_url must be an http(s) URL, not {base_url!r}")
    if parts.scheme == "http" and has_key and not local:
        raise ValueError(f"refusing to send an API key over plain http to {parts.hostname}")
    handlers: list[urllib.request.BaseHandler] = [_NoRedirect()]
    if local:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _is_local(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def advice(err: ApiError, provider: Provider) -> str:
    """One line on what to do about an error, or an empty string."""
    where = f" ({provider.keys_url})" if provider.keys_url else ""
    if err.status == 401:
        return f"Check ${provider.key_env or 'the API key'}{where}."
    if err.status == 402:
        return "This model needs a balance. Top up, or pick another one from `tupai models`."
    if err.status == 404 or err.code == "model_not_found":
        return "Run `tupai models` to see what this provider serves."
    if err.status == 429 and err.retry_after:
        return f"The provider asks to wait {err.retry_after:.0f}s."
    if err.code == "network":
        return "Check your connection, then run `tupai doctor`."
    return ""
