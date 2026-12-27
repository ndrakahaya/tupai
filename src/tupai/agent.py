"""The loop: ask the model, run its tools, check the result, repeat."""

from __future__ import annotations

import json
import os
import secrets
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .api import ApiError, ChatClient, Message, Reply, ToolCall, Usage
from .catalog import Catalog
from .config import Config
from .context import (
    SUMMARIZE,
    close_open_calls,
    compacted,
    estimate_tokens,
    over_limits,
    system_prompt,
)
from .credentials import redact
from .errors import ToolError
from .events import Event, Sink
from .journal import Journal
from .policy import Gate
from .repair import leaked_calls, parse_arguments
from .session import Session
from .shell import Finished
from .tools import Toolbox
from .workspace import known_secrets

DEFAULT_CONTEXT = 128_000
# Models get slower and vaguer long before a million tokens, so compact earlier than they must.
COMFORTABLE_CONTEXT = 200_000
VERIFY_ROUNDS = 3
EMPTY_REPLIES = 2
SAME_CALL_WARNING, SAME_CALL_STOP = 3, 6


@dataclass(slots=True)
class Turn:
    """How one request to the agent went."""

    status: str = "done"  # done, unverified, limit, loop, interrupted
    text: str = ""
    steps: int = 0
    usage: Usage = field(default_factory=Usage)
    cost: float | None = None
    seconds: float = 0.0
    changed: list[str] = field(default_factory=list)
    verified: bool | None = None  # None: there was nothing to verify

    @property
    def ok(self) -> bool:
        return self.status == "done"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "text": self.text,
            "steps": self.steps,
            "tokens": {
                "input": self.usage.prompt,
                "cached": self.usage.cached,
                "output": self.usage.completion,
            },
            "cost_usd": self.cost,
            "seconds": round(self.seconds, 2),
            "changed": self.changed,
            "verified": self.verified,
        }


class Agent:
    def __init__(
        self,
        config: Config,
        client: ChatClient,
        catalog: Catalog,
        session: Session,
        toolbox: Toolbox,
        gate: Gate,
        journal: Journal,
        execute: Callable[[str], Finished],
        emit: Sink,
    ) -> None:
        self.config = config
        self.client = client
        self.catalog = catalog
        self.session = session
        self.toolbox = toolbox
        self.gate = gate
        self.journal = journal
        self.execute = execute
        self.emit = emit
        self.total = Usage()
        # Frozen for the session: a changed tool list would empty the provider's cache.
        self._specs = toolbox.specs()
        self._ids: set[str] = {
            call["id"] for message in session.messages for call in message.get("tool_calls") or ()
        }
        self._context_used = 0  # tokens in the last request and reply, as the provider counted
        self._uncounted = 0  # messages from this index on are not in that count
        self._broken: dict[str, str] = {}  # call id: why its arguments could not be read
        self._secrets: set[str] = {config.api_key}  # values that must never reach the model
        self._repeats: Counter[str] = Counter()
        self._edited_since_check = False

    def run(self, prompt: str) -> Turn:
        """Work on one request until it is done, stuck, over a limit, or interrupted."""
        turn = Turn()
        started = time.monotonic()
        self.journal.begin()
        self._repeats.clear()
        self._edited_since_check = False
        # Looked up every turn, because .env files change between turns.
        root = self.session.root
        self._secrets = known_secrets(root, Path.home(), os.environ, [self.config.api_key])
        self._prepare_history()
        self.session.add({"role": "user", "content": prompt})
        try:
            self._loop(turn)
        except KeyboardInterrupt:
            turn.status = "interrupted"
            self.session.add(*close_open_calls(self.session.messages, "Interrupted by the user."))
        except BaseException:
            self.session.add(*close_open_calls(self.session.messages, "tupai stopped here."))
            raise
        finally:
            turn.seconds = time.monotonic() - started
            turn.changed = self.journal.changed
            turn.cost = self._cost(turn.usage)
            self.total += turn.usage
        self.emit(Event("done", turn.to_dict()))
        return turn

    def compact(self) -> None:
        """Compact the history now, between turns."""
        if len(self.session.messages) > 1:
            turn = Turn()
            self._compact(turn, "you asked for it", working=False)
            self.total += turn.usage

    def _prepare_history(self) -> None:
        if not self.session.messages:
            prompt = system_prompt(
                self.session.root, verify=self.config.verify, known=self._secrets
            )
            self.session.add({"role": "system", "content": prompt})
        else:
            # A session that was killed mid-step can end with calls nobody answered.
            self.session.add(*close_open_calls(self.session.messages, "tupai stopped here."))

    def _loop(self, turn: Turn) -> None:
        checks = empty = 0
        while True:
            if turn.steps >= self.config.max_steps:
                return self._stop(turn, "limit", f"Stopped after {turn.steps} steps.")
            if self._over_budget(turn):
                return self._stop(turn, "limit", f"Stopped at the ${self.config.max_cost:g} limit.")
            self._compact_if_needed(turn)
            turn.steps += 1
            reply = self._ask(turn)
            if reply.tool_calls:
                if not self._run_calls(reply.tool_calls):
                    return self._stop(turn, "loop", "Stopped: the same call kept repeating.")
                continue
            turn.text = reply.content
            if reply.finish_reason == "length":
                self.session.add(_note("Your reply was cut off at the output limit. Continue it."))
                continue
            if not reply.content.strip() and empty < EMPTY_REPLIES:
                # Reasoning models sometimes think and then say nothing at all.
                empty += 1
                self.session.add(_note("Your reply was empty. Go on, or say what you found."))
                continue
            if not self.config.verify or not self._edited_since_check:
                return None
            problem = self._verify()
            turn.verified = not problem
            if not problem:
                return None
            checks += 1
            if checks > VERIFY_ROUNDS:
                turn.status = "unverified"
                return None
            self.session.add(_note(problem))

    def _stop(self, turn: Turn, status: str, notice: str) -> None:
        turn.status = status
        self.emit(Event("notice", {"text": notice}))

    # Asking the model

    def _ask(self, turn: Turn, *, may_compact: bool = True) -> Reply:
        self.emit(Event("request", {"step": turn.steps}))
        partial: dict[str, list[str]] = {"text": [], "thinking": []}

        def on_delta(kind: str, text: str) -> None:
            if kind in partial:
                partial[kind].append(text)
            self.emit(Event(kind, {"text": text}))

        def on_retry(err: ApiError, wait: float) -> None:
            for pieces in partial.values():
                pieces.clear()
            self.emit(Event("retry", {"text": str(err), "wait": wait}))

        try:
            reply = self.client.stream(
                self._body(self.session.messages),
                conversation=f"tupai-{self.session.id}",
                on_delta=on_delta,
                on_retry=on_retry,
            )
        except KeyboardInterrupt:
            # Keep what was already said, so "go on" makes sense to the model afterwards.
            cut = Reply("".join(partial["text"]), "".join(partial["thinking"]))
            cut.content = f"{cut.content}\n[interrupted by the user]".strip()
            self.session.add(cut.to_message(echo_reasoning=self.client.provider.echo_reasoning))
            raise
        except ApiError as err:
            if not may_compact or not _is_too_long(err):
                raise
            self._compact(turn, "the provider says the request is too long", working=True)
            return self._ask(turn, may_compact=False)
        turn.usage += reply.usage
        if not reply.tool_calls:
            reply.content, reply.tool_calls = leaked_calls(reply.content, self.toolbox.tools)
        self._tidy_calls(reply.tool_calls)
        self.session.add(reply.to_message(echo_reasoning=self.client.provider.echo_reasoning))
        self._context_used = reply.usage.prompt + reply.usage.completion or sum(
            map(estimate_tokens, self.session.messages)
        )
        self._uncounted = len(self.session.messages)
        self.emit(Event("message", {"text": reply.content}))
        return reply

    def _body(self, messages: list[Message]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "tools": self._specs,
        }
        if self.client.provider.ask_parallel_calls:
            body["parallel_tool_calls"] = True
        if limit := self._reply_limit():
            body["max_tokens"] = limit
        if self.config.effort:
            body["reasoning_effort"] = self.config.effort
        return body

    def _window(self) -> int:
        """The model's context window, as far as anyone knows."""
        return (
            self.config.context or self.catalog.find(self.config.model).context or DEFAULT_CONTEXT
        )

    def _reply_limit(self) -> int:
        """The cap on one reply. A provider's default must not crowd out a small window."""
        return self.config.max_tokens or min(self.client.provider.max_tokens, self._window() // 4)

    def _tidy_calls(self, calls: list[ToolCall]) -> None:
        """Give every call a unique id and valid JSON, before either becomes history."""
        for call in calls:
            if not call.id or call.id in self._ids:
                call.id = f"call_{secrets.token_hex(16)}"
            self._ids.add(call.id)
            try:
                arguments = parse_arguments(call.arguments)
            except ToolError as err:
                arguments = {}
                self._broken[call.id] = str(err)
            if not _is_json_object(call.arguments):
                call.arguments = json.dumps(arguments, ensure_ascii=False)

    def _cost(self, usage: Usage) -> float | None:
        price = self.config.price or self.catalog.find(self.config.model, wait=2.0).price
        return price.cost(usage) if price else None

    def _over_budget(self, turn: Turn) -> bool:
        if not self.config.max_cost:
            return False
        return (self._cost(self.total + turn.usage) or 0.0) >= self.config.max_cost

    # Running tools

    def _run_calls(self, calls: list[ToolCall]) -> bool:
        """Run a reply's calls in order. False means the model is going in circles."""
        stuck = False
        for call in calls:
            text = self._run_call(call)
            seen = f"{call.name}\0{call.arguments}\0{text}"
            self._repeats[seen] += 1
            count = self._repeats[seen]
            stuck = stuck or count >= SAME_CALL_STOP
            if count >= SAME_CALL_WARNING:
                text += (
                    f"\n[tupai: this exact call has now returned the same result {count} times. "
                    "Try something different, or finish and say what is blocking you.]"
                )
            self.session.add({"role": "tool", "tool_call_id": call.id, "content": text})
        return not stuck

    def _run_call(self, call: ToolCall) -> str:
        """Run one call and return what the model should read about it."""
        title = call.name
        try:
            if problem := self._broken.pop(call.id, ""):
                raise ToolError(problem)
            action = self.toolbox.prepare(call.name, json.loads(call.arguments))
            title = action.request.title
            self.emit(
                Event(
                    "call",
                    {
                        "id": call.id,
                        "name": call.name,
                        "title": title,
                        "kind": action.request.kind,
                        "diff": action.diff,
                    },
                )
            )
            decision = self.gate.check(action.request)
            if not decision.allowed:
                self.emit(Event("denied", {"id": call.id, "name": call.name, "title": title}))
                return f"Not run. {decision.note}"
            result = action.run()
        except (ToolError, OSError) as err:
            failure = {"id": call.id, "name": call.name, "title": title, "ok": False}
            self.emit(Event("result", {**failure, "note": str(err)}))
            # An error can quote the file it is about, so it is cleaned like any other result.
            return redact(f"Error: {err}", self._secrets)
        if action.request.kind == "edit":
            self._edited_since_check = True
            self._repeats.clear()  # the same failure after a new attempt is not going in circles
        elif action.request.command == self.config.verify and result.ok:
            self._edited_since_check = False  # the model just ran the check itself
        self.emit(
            Event(
                "result",
                {
                    "id": call.id,
                    "name": call.name,
                    "title": title,
                    "ok": result.ok,
                    "note": result.note,
                    "output": "" if result.ok else result.output,
                },
            )
        )
        return self._fit(redact(result.text, self._secrets))

    def _fit(self, text: str) -> str:
        """Keep a result under the provider's size cap, whatever produced it."""
        cap = self.client.provider.limits.tool_result_bytes - 1024
        data = text.encode("utf-8", "replace")
        if len(data) <= cap:
            return text
        return data[:cap].decode("utf-8", "ignore") + "\n[cut: the result was too large]"

    def _verify(self) -> str:
        """Run the verify command. Returns what to tell the model, or nothing if it passed."""
        command = self.config.verify
        self.emit(Event("verify", {"title": command}))
        done = self.execute(command)
        self._edited_since_check = False
        note = f"{done.stopped or f'exit {done.exit_code}'} · {done.seconds:.1f}s"
        shown = {"title": command, "ok": done.ok, "note": note}
        self.emit(Event("verified", {**shown, "output": "" if done.ok else done.gist}))
        if done.ok:
            return ""
        self._edited_since_check = True
        output = redact(done.output, self._secrets) or "(no output)"
        status = done.stopped or f"exit code {done.exit_code}"
        return (
            f"The check `{command}` failed with {status}:\n{output}\n\n"
            "Fix the cause and finish again. If the check itself is wrong, say so instead."
        )

    # Keeping the history small enough

    def _compact_if_needed(self, turn: Turn) -> None:
        reason = over_limits(self.session.messages, self.client.provider.limits)
        if not reason:
            window = self._window()
            if not self.config.context:
                window = min(window, COMFORTABLE_CONTEXT)
            waiting = self.session.messages[self._uncounted :]
            used = self._context_used + sum(map(estimate_tokens, waiting))
            if used < window - max(window // 5, self._reply_limit()):
                return
            reason = f"{used:,} of {window:,} tokens"
        self._compact(turn, reason, working=True)

    def _compact(self, turn: Turn, reason: str, *, working: bool) -> None:
        self.emit(Event("compact", {"text": reason}))
        history = self.session.messages
        # A request nobody has worked on yet is carried over word for word, not summarized.
        fresh = str(history[-1]["content"]) if working and history[-1]["role"] == "user" else ""
        past = history[:-1] if fresh else history
        summary = ""
        if len(past) > 2:
            # Asking on top of the full history means that history is read from cache.
            try:
                reply = self.client.stream(
                    self._body([*past, {"role": "user", "content": SUMMARIZE}]),
                    conversation=f"tupai-{self.session.id}",
                )
                summary = reply.content.strip()
                turn.usage += reply.usage
            except ApiError:
                pass  # the requests and file list still carry the essentials
        self.session.replace(compacted(past, summary, self.journal.changed, fresh, working=working))
        self._context_used = 0
        self._uncounted = 0


def _is_too_long(err: ApiError) -> bool:
    text = f"{err.code} {err}".lower()
    return err.status == 413 or any(
        sign in text
        for sign in (
            "context length",
            "context_length",
            "max_tokens_exceeded",
            "messages_too_long",
            "too_many_tool_calls",
        )
    )


def _is_json_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


def _note(text: str) -> Message:
    return {"role": "user", "content": f"[tupai] {text}"}
