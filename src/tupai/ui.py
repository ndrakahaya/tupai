"""The terminal: shows what the agent does and asks before it does it."""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
from collections.abc import Callable
from typing import Any, TextIO

from .diffs import Diff, Row
from .events import Event
from .i18n import Text
from .markdown import MarkdownStream
from .policy import Decision, Request

RESET, BOLD, DIM = "\x1b[0m", "\x1b[1m", "\x1b[2m"
RED, GREEN, YELLOW, BLUE, CYAN = (f"\x1b[{code}m" for code in (31, 32, 33, 34, 36))
FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
VERBS = {
    "read_file": "Read",
    "list_files": "List",
    "search": "Search",
    "edit_file": "Edit",
    "write_file": "Write",
    "run_command": "Run",
}
DIFF_ROWS = 40
# Characters that could make an approval prompt look different from what would run.
_CONTROL = "\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069"
_HIDDEN = re.compile(
    f"[{_CONTROL}\u00ad\u200b-\u200d\u2060-\u2065\ufeff\ufff9-\ufffb\U000e0000-\U000e007f]"
)
_UNSAFE = re.compile(f"[{_CONTROL}]")


def visible(text: str) -> str:
    """Commands, paths and code: control and invisible characters show up as escapes."""
    return _HIDDEN.sub(lambda found: f"\\u{{{ord(found[0]):x}}}", text.replace("\r\n", "\n"))


def prose(text: str) -> str:
    """The model's own words: drop what could move the cursor or reorder text."""
    return _UNSAFE.sub("", text)


class Terminal:
    def __init__(
        self,
        out: TextIO,
        text: Text,
        *,
        color: bool,
        animate: bool,
        show_thinking: bool = False,
        show_text: bool = True,
        read: Callable[[str], str] = input,
    ) -> None:
        self.out = out
        self.text = text
        self.color = color
        self.show_thinking = show_thinking
        self.show_text = show_text
        self.read = read
        self._status = _Status(out, animate, self.paint)
        self._markdown = MarkdownStream(shutil.get_terminal_size().columns if color else 0)
        self._mid_text = False
        self._thinking = False
        self._written = 0
        self._call: dict[str, Any] = {}
        self._asked = False

    # Output

    def paint(self, text: str, *styles: str) -> str:
        return "".join(styles) + text + RESET if self.color and text else text

    def line(self, text: str = "") -> None:
        self._status.stop()
        print(text, file=self.out, flush=True)

    def __call__(self, event: Event) -> None:
        handler = getattr(self, f"_on_{event.kind}", None)
        if handler:
            handler(event.data)

    def _on_request(self, data: dict[str, Any]) -> None:
        self._written = 0
        self._status.start(self.text("thinking"))

    def _on_thinking(self, data: dict[str, Any]) -> None:
        if not self.show_thinking:
            return
        self._status.stop()
        self._thinking = True
        self._write(self.paint(prose(data["text"]), DIM))

    def _on_text(self, data: dict[str, Any]) -> None:
        if not self.show_text:
            return
        text = prose(data["text"])
        if not self._mid_text:
            if not text.strip():
                return
            self._status.stop()
            self._write("\n\n" if self._thinking else "\n")
            self._mid_text, self._thinking = True, False
            text = text.lstrip("\n")
        self._write(self._markdown.feed(text) if self.color else text)

    def _on_tool(self, data: dict[str, Any]) -> None:
        self._written += len(data["text"])
        if self._written > 400:
            self._end_text()
            self._status.start(f"{self.text('writing')} {self._written / 1000:.1f} KB")

    def _on_message(self, data: dict[str, Any]) -> None:
        self._end_text()

    def _end_text(self) -> None:
        if not (self._mid_text or self._thinking):
            return
        self._status.stop()
        if self._mid_text:
            self._write(self._markdown.close() if self.color else "")
        self._write("\n\n")
        self._mid_text = self._thinking = False

    def _on_call(self, data: dict[str, Any]) -> None:
        self._end_text()
        self._call, self._asked = data, False
        if data["kind"] in ("run", "mcp"):
            self._status.start(f"{self.text('running')} {_first_line(data['title'])}")

    def _on_result(self, data: dict[str, Any]) -> None:
        self._status.stop()
        if self._asked:
            if not data["ok"] or data["name"] == "run_command":
                self.line(f"  {self._note(data)}")
        else:
            self.line(self._row(data["name"], data["title"], self._note(data), data["ok"]))
            if data["ok"] and self._call.get("diff"):
                self._show_diff(self._call["diff"], DIFF_ROWS)
        self._show_output(data)
        self._call, self._asked = {}, False

    def _on_denied(self, data: dict[str, Any]) -> None:
        note = self.paint(self.text("denied"), YELLOW)
        if self._asked:
            self.line(f"  {note}")
        else:
            self.line(self._row(data["name"], data["title"], note, None))
        self._call, self._asked = {}, False

    def _on_verify(self, data: dict[str, Any]) -> None:
        self._status.start(f"{self.text('checking')} {_first_line(data['title'])}")

    def _on_verified(self, data: dict[str, Any]) -> None:
        word = self.text("passed" if data["ok"] else "failed")
        note = f"{word} · {data['note'].rsplit(' · ', 1)[-1]}"
        note = self.paint(note, GREEN if data["ok"] else RED)
        self.line(self._row("Verify", data["title"], note, data["ok"]))
        self._show_output(data)

    def _on_retry(self, data: dict[str, Any]) -> None:
        self._end_text()
        text = self.text("retry", text=visible(data["text"]), wait=data["wait"])
        self.line(self.paint(text, YELLOW))

    def _on_compact(self, data: dict[str, Any]) -> None:
        self._end_text()
        self.line(self.paint(self.text("compact", text=data["text"]), DIM))
        self._status.start(self.text("thinking"))

    def _on_notice(self, data: dict[str, Any]) -> None:
        self._end_text()
        self.line(self.paint(visible(data["text"]), YELLOW))

    def _on_error(self, data: dict[str, Any]) -> None:
        self._end_text()
        text = f"{self.text('error')}: {visible(data['text'])}"
        self.line(self.paint(text, RED))

    def _on_done(self, data: dict[str, Any]) -> None:
        self._end_text()
        if data["status"] == "interrupted":
            self.line(self.paint(self.text("interrupted"), YELLOW))
        tokens = data["tokens"]
        if not data["steps"] or not tokens["input"]:
            return
        cached = round(100 * tokens["cached"] / tokens["input"])
        summary = self.text(
            "summary",
            steps=data["steps"],
            input=_short(tokens["input"]),
            cached=cached,
            output=_short(tokens["output"]),
        )
        if data["cost_usd"] is not None:
            summary += f" · ${data['cost_usd']:.4f}"
        self.line(self.paint(f"{summary} · {data['seconds']:.1f}s", DIM))

    # Approval

    def ask(self, request: Request, risk: str) -> Decision:
        """Show exactly what would happen and wait for an answer."""
        self._status.stop()
        self._asked = True
        name = self._call.get("name", request.kind)
        self.line(self._row(name, request.title, "", None, full=True))
        change: Diff | None = self._call.get("diff")
        if change:
            self._show_diff(change)  # all of it, however long: this is what gets approved
        if risk:
            self.line(self.paint(f"  {self.text.risk(risk)}", RED, BOLD))
        choices = self.text("choices_once" if risk or not request.key else "choices")
        question = self.text(f"ask_{request.kind}")
        prompt = f"  {self.paint(question, BOLD)} {self.paint(choices, DIM)} "
        answer = self._answer(prompt)
        word = answer.lower()
        always = {"a", "always", "selalu", *(("s",) if self.text.language == "id" else ())}
        no = {"n", "no", "tidak", *(("t",) if self.text.language == "id" else ())}
        if word in ("y", "yes", "ya"):
            return Decision(True)
        if word in always and not risk:
            return Decision(True, always=True)
        if word in no | always:
            return Decision(False, "The user said no. Ask what they want instead.")
        return Decision(False, f"The user said no, and wrote: {answer}")

    def confirm(self, question: str) -> bool:
        choice = "[y]a  [t]idak" if self.text.language == "id" else "[y]es  [n]o"
        prompt = f"{self.paint(question, BOLD)} {self.paint(choice, DIM)} "
        return self._answer(prompt).lower() in ("y", "yes", "ya")

    def _answer(self, prompt: str) -> str:
        # Readline has to know which characters take no space, or editing garbles the line.
        guarded = re.sub(r"(\x1b\[[0-9;]*m)", "\x01\\1\x02", prompt)
        while True:
            try:
                answer = self.read(guarded).strip()
            except EOFError:
                self.line()
                return "n"
            if answer:
                return answer

    # Pieces

    def _write(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()

    def _row(self, name: str, title: str, note: str, ok: bool | None, *, full: bool = False) -> str:
        color = {True: GREEN, False: RED, None: YELLOW}[ok]
        shown = visible(title)
        if full:
            shown = shown.replace("\n", "\n    ")
        else:
            shown = _first_line(shown, max(20, shutil.get_terminal_size().columns - 40))
        verb = self.paint(VERBS.get(name, name), BOLD)
        return "  ".join(filter(None, (f"{self.paint('●', color)} {verb}", shown, note)))

    def _note(self, data: dict[str, Any]) -> str:
        return self.paint(visible(data["note"]), DIM if data["ok"] else RED)

    def _show_output(self, data: dict[str, Any]) -> None:
        for line in filter(None, str(data.get("output", "")).split("\n")):
            self.line(self.paint(f"    {_first_line(visible(line), 100)}", DIM))

    def _show_diff(self, change: Diff, limit: int | None = None) -> None:
        rows = list(change.rows)
        for end in (0, -1):  # blank lines around a change say nothing about it
            while rows and rows[end].sign == " " and not rows[end].text.strip():
                rows.pop(end)
        width = len(str(max((row.number for row in rows), default=0)))
        for row in rows[:limit]:
            self.line(self._diff_line(row, width))
        if limit and len(rows) > limit:
            more = self.text("more_lines", count=len(rows) - limit)
            self.line(self.paint(f"    {more}", DIM))

    def _diff_line(self, row: Row, width: int) -> str:
        if row.sign == "~":
            return self.paint(f"    {'⋮':>{width}}", DIM)
        number = self.paint(f"    {row.number:>{width}}", DIM)
        color = {"+": GREEN, "-": RED}.get(row.sign)
        body = f"{row.sign} {visible(row.text)}".rstrip()
        return f"{number} {self.paint(body, color) if color else body}".rstrip()


class _Status:
    """One animated line under the output, gone as soon as there is something to print."""

    def __init__(self, out: TextIO, animate: bool, paint: Callable[..., str]) -> None:
        self._out = out
        self._animate = animate
        self._paint = paint
        self._label = ""
        self._since = 0.0
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self, label: str) -> None:
        if not self._animate:
            return
        with self._lock:
            if not self._label:
                self._since = time.monotonic()
            self._label = label
        if self._thread is None:
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            if self._label:
                self._out.write("\r\x1b[K")
                self._out.flush()
            self._label = ""

    def _spin(self) -> None:
        for tick in range(1 << 62):
            time.sleep(0.08)
            with self._lock:
                if not self._label:
                    continue
                elapsed = time.monotonic() - self._since
                width = shutil.get_terminal_size().columns
                text = visible(self._label)[: max(10, width - 12)]
                clock = f" {elapsed:.0f}s" if elapsed >= 1 else ""
                frame = self._paint(FRAMES[tick % len(FRAMES)], CYAN)
                self._out.write(f"\r{frame} {self._paint(text + clock, DIM)}\x1b[K")
                self._out.flush()


class JsonLines:
    """One JSON object per event, for scripts. Streaming deltas are left out."""

    SKIP = frozenset({"request", "text", "thinking", "tool"})

    def __init__(self, out: TextIO) -> None:
        self.out = out

    def __call__(self, event: Event) -> None:
        if event.kind in self.SKIP or (event.kind == "message" and not event.data["text"]):
            return
        data = {
            key: value.stat if isinstance(value, Diff) else value
            for key, value in event.data.items()
            if value is not None or key in ("cost_usd", "verified")
        }
        row = json.dumps({"event": event.kind, **data}, ensure_ascii=False)
        print(row, file=self.out, flush=True)


def _first_line(text: str, width: int = 60) -> str:
    first, _, rest = text.partition("\n")
    if len(first) > width:
        return first[: width - 1] + "…"
    return first + (" …" if rest else "")


def _short(number: int) -> str:
    if number < 1_000:
        return str(number)
    if number < 1_000_000:
        return f"{number / 1_000:.1f}k"
    return f"{number / 1_000_000:.2f}M"
