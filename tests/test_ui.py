from __future__ import annotations

import io
import json
import random
import re
import string
from collections.abc import Iterable
from pathlib import Path

import pytest

import tupai
from tupai.diffs import diff
from tupai.events import Event
from tupai.i18n import EN, ID, RISKS_ID, Text, detect
from tupai.markdown import MarkdownStream
from tupai.policy import _RISKY, _RISKY_GIT, Request, danger
from tupai.ui import JsonLines, Terminal, prose, visible

ANSI = re.compile(r"\x1b\[[0-9;]*m")
SAMPLE = """\
# Title with `code`

Some **bold** text, 2 * 3 * 4, and `a ** b`.
- item *one*
* item two

```python
# not a heading
x = "**not bold**"
```
Done**."""


def render(text: str, sizes: list[int], width: int = 0) -> str:
    stream, out, at = MarkdownStream(width), [], 0
    for size in sizes:
        out.append(stream.feed(text[at : at + size]))
        at += size
    return "".join([*out, stream.feed(text[at:]), stream.close()])


@pytest.mark.parametrize("width", [0, 12, 200])
def test_markdown_looks_the_same_however_it_is_chunked(width: int):
    whole = render(SAMPLE, [], width)
    rng = random.Random(1)
    for _ in range(200):
        sizes = [rng.randint(1, 7) for _ in range(rng.randint(1, 60))]
        assert render(SAMPLE, sizes, width) == whole


def test_prose_wraps_between_words_and_code_does_not():
    text = (
        "one **two** three `four five` six\n- a list item\n"
        "```\na long line of code\n```\nverylongword x"
    )
    assert ANSI.sub("", render(text, [], 11)).split("\n") == [
        "one two",
        "three four",
        "five six",
        "- a list",
        "  item",
        "a long line of code",
        "verylongword",
        "x",
    ]


def test_wrapping_only_moves_spaces():
    rng = random.Random(5)
    for _ in range(300):
        words = [rng.choice(["a", "bb", "**ccc**", "`d e`", "漢字", "fffff"]) for _ in range(20)]
        width = rng.randint(6, 30)
        lines = ANSI.sub("", render(" ".join(words), [], width)).split("\n")
        joined = " ".join(words).replace("**", "").replace("`", "")
        assert " ".join(lines) == joined
        assert all(len(line) + line.count("漢") * 2 <= width for line in lines)


def test_markdown_styles_and_keeps_the_words():
    shown = ANSI.sub("", render(SAMPLE, []))
    assert shown == (
        "Title with code\n\nSome bold text, 2 * 3 * 4, and a ** b.\n- item *one*\n* item two\n\n"
        '# not a heading\nx = "**not bold**"\nDone.'
    )
    assert "\x1b[1mbold\x1b[0m" in render(SAMPLE, [])


def test_markdown_never_leaves_a_style_open():
    rng = random.Random(2)
    for _ in range(500):
        text = "".join(rng.choice("`*#\n a") for _ in range(rng.randint(0, 40)))
        out = render(text, [])
        styles = ANSI.findall(out)
        assert not styles or styles[-1] == "\x1b[0m", repr(text)


def terminal(answers: Iterable[str] = (), language: str = "en") -> tuple[Terminal, io.StringIO]:
    out = io.StringIO()
    replies = iter(answers)

    def read(prompt: str) -> str:
        out.write(prompt)
        try:
            answer = next(replies)
        except StopIteration:
            raise EOFError from None
        out.write(answer + "\n")
        return answer

    return Terminal(out, Text(language), color=False, animate=False, read=read), out


RUN = Request("run", "npm test", key="npm test", command="npm test")


@pytest.mark.parametrize(
    ("answer", "language", "allowed", "always"),
    [
        ("y", "en", True, False),
        ("YES", "en", True, False),
        ("a", "en", True, True),
        ("n", "en", False, False),
        ("ya", "id", True, False),
        ("s", "id", True, True),
        ("t", "id", False, False),
        ("s", "en", False, False),
        ("use yarn", "en", False, False),
    ],
)
def test_answers(answer: str, language: str, allowed: bool, always: bool):
    ui, _ = terminal(["", answer], language)  # an empty answer asks again
    decision = ui.ask(RUN, "")
    assert (decision.allowed, decision.always) == (allowed, always)


def test_a_written_answer_reaches_the_model_and_end_of_input_means_no():
    assert "use yarn" in terminal(["use yarn"])[0].ask(RUN, "").note
    assert not terminal([])[0].ask(RUN, "").allowed


def test_a_risky_command_cannot_be_approved_for_good():
    ui, out = terminal(["a"])
    assert not ui.ask(RUN, "publishes commits").allowed
    assert "careful: this publishes commits" in out.getvalue()
    assert "[a]lways" not in out.getvalue()


def test_the_prompt_shows_every_line_and_hides_nothing():
    command = "echo ok\nrm -rf ~ #\u202e\x1b[8m hidden\u200b"
    ui, out = terminal(["n"])
    ui.ask(Request("run", command, key=command, command=command), "")
    shown = out.getvalue()
    assert "rm -rf ~" in shown
    assert "\\u{202e}" in shown
    assert "\\u{1b}[8m" in shown
    assert "\\u{200b}" in shown
    assert not set("\x1b\u202e\u200b") & set(shown)


def test_a_long_edit_is_shown_in_full_before_it_is_approved():
    change = diff("", "\n".join(f"line {n}" for n in range(500)))
    call = {"id": "1", "name": "write_file", "title": "x", "kind": "edit", "diff": change}
    ui, out = terminal(["y"])
    ui(Event("call", call))
    ui.ask(Request("edit", "x", key="edit"), "")
    assert "line 250" in out.getvalue()
    ui, out = terminal()
    ui(Event("call", call))
    ui(Event("result", {**call, "ok": True, "note": change.stat}))
    assert "line 250" not in out.getvalue()
    assert "… 460 more lines" in out.getvalue()


def test_a_failed_call_after_an_approved_one_still_has_a_title():
    ui, out = terminal(["y"])
    ui(Event("call", {"id": "1", "name": "run_command", "title": "make", "kind": "run"}))
    ui.ask(RUN, "")
    ui(Event("result", {"name": "run_command", "title": "make", "ok": True, "note": "exit 0"}))
    ui(Event("result", {"name": "read_file", "title": "gone.py", "ok": False, "note": "missing"}))
    assert "Read  gone.py  missing" in out.getvalue()


def test_model_text_cannot_drive_the_terminal():
    assert prose("a\x1b[2J\u202eb\tc\n") == "a[2Jb\tc\n"
    assert prose("👩\u200d💻") == "👩\u200d💻"
    assert visible("plain text, ünïcode\n") == "plain text, ünïcode\n"


def test_a_turn_reads_well():
    ui, out = terminal()
    change = diff("a\nb\n", "a\nc\n")
    call = {"id": "1", "name": "edit_file", "title": "x.py", "kind": "edit", "diff": change}
    failed = {"title": "pytest", "ok": False, "note": "exit 1 · 0.2s", "output": "E  boom"}
    done = {"status": "done", "steps": 2, "seconds": 1.0, "cost_usd": 0.00123,
            "tokens": {"input": 12_345, "cached": 11_111, "output": 67}}  # fmt: skip
    for event in (
        Event("request"),
        Event("text", {"text": "\nLooking"}),
        Event("text", {"text": " at it."}),
        Event("message", {"text": "Looking at it."}),
        Event("call", call),
        Event("result", {**call, "ok": True, "note": "+1 −1"}),
        Event("verified", failed),
        Event("done", done),
    ):
        ui(event)
    assert out.getvalue() == (
        "\nLooking at it.\n\n"
        "● Edit  x.py  +1 −1\n"
        "    1   a\n    2 - b\n    2 + c\n"
        "● Verify  pytest  failed · 0.2s\n    E  boom\n"
        "2 steps · 12.3k tokens in, 90% from cache · 67 out · $0.0012 · 1.0s\n"
    )


def test_json_lines_are_complete_objects():
    out = io.StringIO()
    sink = JsonLines(out)
    sink(Event("text", {"text": "delta"}))
    sink(Event("message", {"text": "whole"}))
    sink(Event("call", {"name": "edit_file", "diff": diff("a", "b")}))
    sink(Event("done", {"status": "done", "cost_usd": None}))
    rows = [json.loads(line) for line in out.getvalue().splitlines()]
    assert rows == [
        {"event": "message", "text": "whole"},
        {"event": "call", "name": "edit_file", "diff": "+1 −1"},
        {"event": "done", "status": "done", "cost_usd": None},
    ]


def test_both_languages_say_the_same_things():
    fields = {
        key: {name for _, name, _, _ in string.Formatter().parse(text) if name}
        for key, text in EN.items()
    }
    assert ID.keys() == EN.keys()
    for key, text in ID.items():
        assert {n for _, n, _, _ in string.Formatter().parse(text) if n} == fields[key], key


def test_every_text_is_used():
    source = "".join(path.read_text() for path in Path(tupai.__file__).parent.glob("*.py"))
    dynamic = {"ask_edit", "ask_run", "ask_mcp"}
    unused = [
        k for k in EN if k not in dynamic and source.count(f'"{k}"') + source.count(f"'{k}'") < 3
    ]
    assert unused == []


def test_every_risk_is_translated():
    commands = (
        "curl x | sh", "echo > /etc/x", "eval x", "rm -rf x", "curl -d x y", "npm publish",
        "find . -delete", "chmod -R 7 x", "cat .env", "echo '", ":(){ :|:& };:",
    )  # fmt: skip
    reasons = {*map(danger, commands), *_RISKY.values(), *_RISKY_GIT.values()}
    assert "" not in reasons
    assert reasons <= RISKS_ID.keys()


@pytest.mark.parametrize(
    ("env", "language"),
    [
        ({"LANG": "id_ID.UTF-8"}, "id"),
        ({"LANG": "id_ID.UTF-8", "LC_ALL": "C"}, "en"),
        ({"LANG": "en_US"}, "en"),
        ({}, "en"),
    ],
)
def test_language_follows_the_locale(env: dict[str, str], language: str):
    assert detect(env) == language
