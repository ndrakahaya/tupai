from __future__ import annotations

import random

import pytest

from tupai.diffs import diff
from tupai.edits import replace
from tupai.errors import ToolError

CODE = """\
class Shop:
    def total(self):
        if self.items:
            return sum(self.items)
        return 0

    def count(self):
        return len(self.items)
"""


def test_exact_match():
    assert replace("a b c", "b", "x") == "a x c"


def test_refuses_an_ambiguous_match_and_says_where():
    with pytest.raises(ToolError, match=r"2 places \(lines 1, 3\)"):
        replace("x = 1\ny = 2\nx = 1\n", "x = 1", "x = 3")


def test_replace_all():
    assert replace("a a a", "a", "b", everywhere=True) == "b b b"


@pytest.mark.parametrize(("old", "new"), [("", "x"), ("  \n", "x"), ("a", "a")])
def test_refuses_an_edit_that_says_nothing(old: str, new: str):
    with pytest.raises(ToolError):
        replace("a", old, new)


def test_corrects_missing_indentation():
    old = "if self.items:\n    return sum(self.items)\nreturn 0"
    new = "if not self.items:\n    return 0\nreturn sum(\n    self.items\n)"
    expected = CODE.replace(
        "        if self.items:\n            return sum(self.items)\n        return 0",
        "        if not self.items:\n            return 0\n        return sum(\n"
        "            self.items\n        )",
    )
    assert replace(CODE, old, new) == expected


def test_corrects_spaces_where_the_file_uses_tabs():
    text = "func main() {\n\tif ok {\n\t\trun()\n\t}\n}\n"
    old = "    if ok {\n        run()\n    }"
    new = "    if ok {\n        for {\n            run()\n        }\n    }"
    expected = "func main() {\n\tif ok {\n\t\tfor {\n\t\t\trun()\n\t\t}\n\t}\n}\n"
    assert replace(text, old, new) == expected


def test_corrects_tabs_where_the_file_uses_spaces():
    text = "def f():\n    if ok:\n        run()\n"
    assert replace(text, "\tif ok:\n\t\trun()", "\tif ok:\n\t\twhile 1:\n\t\t\trun()") == (
        "def f():\n    if ok:\n        while 1:\n            run()\n"
    )


def test_ignores_line_numbers_copied_from_read_file():
    old = "7\t    def count(self):\n8\t        return len(self.items)"
    new = "7\t    def count(self):\n8\t        return len(self.items or ())"
    assert "len(self.items or ())" in replace(CODE, old, new)
    assert "\t" not in replace(CODE, old, new)


def test_refuses_to_guess_when_the_indentation_is_uneven():
    with pytest.raises(ToolError, match="indentation"):
        replace(CODE, "def count(self):\nreturn len(self.items)", "def count(self):\nreturn 1")


def test_never_applies_a_near_match_but_shows_it():
    with pytest.raises(ToolError) as caught:
        replace(CODE, "        return len(self.item)", "        return 1")
    assert "8\t        return len(self.items)" in str(caught.value)


def test_says_when_nothing_is_close():
    with pytest.raises(ToolError, match="Read the file again"):
        replace(CODE, "import numpy as np", "import math")


def test_keeps_windows_line_endings():
    assert replace("a\r\nb\r\nc\r\n", "a\nb", "a\nx") == "a\r\nx\r\nc\r\n"


def test_loose_match_must_be_unique_too():
    text = "    go()\n        go()\n"
    with pytest.raises(ToolError, match="2 places"):
        replace(text, "go() ", "stop()")


def test_an_edit_changes_only_the_lines_it_names():
    """Dedent a random block, edit it, and check that every other line is untouched."""
    rng = random.Random(7)
    for _ in range(300):
        lines = [" " * 4 * rng.randint(1, 4) + f"line_{n}()" for n in range(rng.randint(5, 30))]
        at = rng.randrange(len(lines) - 2)
        size = rng.randint(1, min(4, len(lines) - at))
        block = lines[at : at + size]
        shift = min(len(line) - len(line.lstrip()) for line in block)
        old = "\n".join(line[shift:] for line in block)
        new = old.replace("line_", "done_")
        expected = [*lines[:at], *(b.replace("line_", "done_") for b in block), *lines[at + size :]]
        assert replace("\n".join(lines), old, new) == "\n".join(expected)


def test_diff_numbers_lines_and_counts_changes():
    change = diff("a\nb\nc\nd\ne\nf\n", "a\nb\nC\nd\ne\nf\n", context=1)
    assert [(row.sign, row.number, row.text) for row in change.rows] == [
        (" ", 2, "b"),
        ("-", 3, "c"),
        ("+", 3, "C"),
        (" ", 4, "d"),
    ]
    assert change.stat == "+1 −1"


def test_diff_is_quick_on_long_files():
    before = [f"line {n}" for n in range(60_000)]
    after = [*before[:30_000], "new", *before[30_000:]]
    change = diff("\n".join(before), "\n".join(after))
    assert (change.added, change.removed) == (1, 0)
    assert change.rows[2].number == 30_001


def test_diff_rebuilds_the_new_text():
    rng = random.Random(3)
    for _ in range(200):
        before = [str(rng.randint(0, 5)) for _ in range(rng.randint(0, 12))]
        after = [str(rng.randint(0, 5)) for _ in range(rng.randint(0, 12))]
        change = diff("\n".join(before), "\n".join(after), context=99)
        assert [r.text for r in change.rows if r.sign in "+ "] == (after if change.rows else [])
        assert [r.text for r in change.rows if r.sign in "- "] == (before if change.rows else [])
