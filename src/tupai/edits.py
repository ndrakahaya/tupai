"""Finding the text an edit refers to.

Fast models often get the code right and the whitespace wrong. An edit that differs from the
file only in whitespace is applied, and re-indented to fit. Anything looser is refused, with
the closest region in the error, because a guess that lands in the wrong place costs more than
another try.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict

from .errors import ToolError

_NUMBERED = re.compile(r"^\s*\d+\t")


def replace(text: str, old: str, new: str, *, everywhere: bool = False) -> str:
    """Return text with old replaced by new, or raise ToolError saying what to fix."""
    if not old.strip():
        raise ToolError("`old` is empty. Quote the exact lines to replace.")
    if old == new:
        raise ToolError("`old` and `new` are identical, so there is nothing to change.")

    crlf = "\r\n" in text
    body, old, new = _unix(text), _unix(old), _unix(new)
    if old not in body and all(_NUMBERED.match(line) for line in old.splitlines() if line.strip()):
        old, new = _strip_numbers(old), _strip_numbers(new)

    count = body.count(old)
    if count == 1 or (count and everywhere):
        result = body.replace(old, new)
    elif count:
        raise ToolError(
            f"`old` matches {count} places (lines {_join(_line_numbers(body, old))}). "
            "Quote more surrounding lines, or set replace_all."
        )
    else:
        result = _replace_loose(body, old, new, everywhere)
    return result.replace("\n", "\r\n") if crlf else result


def _replace_loose(body: str, old: str, new: str, everywhere: bool) -> str:
    """Match whole lines with their indentation and trailing space ignored."""
    lines = body.split("\n")
    stripped = [line.strip() for line in lines]
    wanted = _trim_blank(old.split("\n"))
    target = [line.strip() for line in wanted]
    size = len(target)

    starts = [at for at in range(len(lines) - size + 1) if stripped[at : at + size] == target]
    if not starts:
        raise ToolError(_closest(lines, stripped, target))
    if len(starts) > 1 and not everywhere:
        raise ToolError(
            f"`old` matches {len(starts)} places if whitespace is ignored "
            f"(lines {_join([at + 1 for at in starts])}). "
            "Quote more surrounding lines, with their exact indentation."
        )
    replacement = _trim_blank(new.split("\n")) if new.strip() else []
    end = len(lines)
    for at in reversed(starts):
        if at + size > end:
            continue  # overlaps the match below it
        end = at
        lines[at : at + size] = _reindent(replacement, wanted, lines[at : at + size])
    return "\n".join(lines)


def _reindent(new: list[str], quoted: list[str], found: list[str]) -> list[str]:
    """Carry the correction from the quoted lines to the file's lines over to the new ones."""
    fixes: dict[str, str] = {}
    for theirs, ours in zip(quoted, found, strict=True):
        if theirs.strip() and fixes.setdefault(_indent(theirs), _indent(ours)) != _indent(ours):
            raise ToolError(
                "`old` only matches with its indentation ignored, and it is too uneven to "
                "correct. Quote the lines with their exact indentation."
            )
    shifted = []
    for line in new:
        indent = _indent(line)
        known = [theirs for theirs in fixes if indent.startswith(theirs)]
        if not line.strip():
            shifted.append("")
        elif known:
            theirs = max(known, key=len)
            deeper = _convert(indent[len(theirs) :], theirs, fixes[theirs])
            shifted.append(fixes[theirs] + deeper + line.lstrip())
        else:
            shifted.append(line)
    return shifted


def _convert(deeper: str, theirs: str, ours: str) -> str:
    """Rewrite further indentation in the file's own tabs or spaces."""
    if not theirs or not ours or theirs[0] == ours[0]:
        return deeper
    if ours[0] == "\t":
        width = max(1, len(theirs) // len(ours))
        return "\t" * (len(deeper) // width)
    return " " * (len(deeper) * max(1, len(ours) // len(theirs)))


def _closest(lines: list[str], stripped: list[str], target: list[str]) -> str:
    """An error that shows the region the model most likely meant."""
    message = "`old` is not in the file."
    index: defaultdict[str, list[int]] = defaultdict(list)
    for offset, line in enumerate(target):
        if len(line) >= 4:
            index[line].append(offset)
    votes: Counter[int] = Counter()
    for at, line in enumerate(stripped):
        for offset in index.get(line, ()):
            votes[at - offset] += 1
    if not votes:
        # No line survives verbatim, so look for near misses of the most telling one.
        key = max(target, key=len)
        for line in difflib.get_close_matches(key, dict.fromkeys(stripped), n=3, cutoff=0.6):
            votes[stripped.index(line) - target.index(key)] += 1

    goal, best, best_at = "\n".join(target)[:4000], 0.0, 0
    for start, _ in votes.most_common(8):
        at = max(0, start)
        window = "\n".join(stripped[at : at + len(target)])[:4000]
        score = difflib.SequenceMatcher(None, window, goal, autojunk=False).ratio()
        if score > best:
            best, best_at = score, at
    if best < 0.5:
        return message + " Read the file again and quote it exactly."
    shown = lines[best_at : best_at + min(len(target), 30)]
    region = "\n".join(f"{best_at + n}\t{line}" for n, line in enumerate(shown, 1))
    return f"{message} The closest text is:\n{region}\nQuote it exactly and try again."


def _line_numbers(text: str, part: str) -> list[int]:
    found, at = [], text.find(part)
    while at >= 0:
        found.append(text.count("\n", 0, at) + 1)
        at = text.find(part, at + len(part))
    return found


def _join(numbers: list[int]) -> str:
    return ", ".join(map(str, numbers[:8])) + (", …" if len(numbers) > 8 else "")


def _strip_numbers(text: str) -> str:
    return "\n".join(_NUMBERED.sub("", line, count=1) for line in text.split("\n"))


def _trim_blank(lines: list[str]) -> list[str]:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def _indent(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _unix(text: str) -> str:
    return text.replace("\r\n", "\n")
