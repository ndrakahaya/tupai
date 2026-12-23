"""Line diffs, trimmed for a terminal."""

from __future__ import annotations

import difflib
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Row:
    """One diff line: sign is '+', '-', ' ' or '~' for skipped lines."""

    sign: str
    number: int
    text: str


@dataclass(frozen=True, slots=True)
class Diff:
    rows: tuple[Row, ...]
    added: int
    removed: int

    @property
    def stat(self) -> str:
        return f"+{self.added} −{self.removed}"


def diff(before: str, after: str, context: int = 2) -> Diff:
    old, new = before.splitlines(), after.splitlines()
    # difflib is quadratic, and most edits touch one spot: compare only what lies between
    # the shared head and tail, plus the context lines around it.
    head = _shared(old, new)
    tail = _shared(old[head:][::-1], new[head:][::-1])
    start = max(0, head - context)
    keep = max(0, tail - context)
    old_part, new_part = old[start : len(old) - keep], new[start : len(new) - keep]

    rows: list[Row] = []
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, old_part, new_part, autojunk=False)
    for group in matcher.get_grouped_opcodes(context):
        if rows:
            rows.append(Row("~", 0, ""))
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                rows += [Row(" ", start + j + 1, new_part[j]) for j in range(j1, j2)]
                continue
            rows += [Row("-", start + i + 1, old_part[i]) for i in range(i1, i2)]
            rows += [Row("+", start + j + 1, new_part[j]) for j in range(j1, j2)]
            removed += i2 - i1
            added += j2 - j1
    return Diff(tuple(rows), added, removed)


def _shared(left: list[str], right: list[str]) -> int:
    count = 0
    for a, b in zip(left, right, strict=False):
        if a != b:
            break
        count += 1
    return count
