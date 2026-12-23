"""Styling and wrapping Markdown while it streams, one character at a time."""

from __future__ import annotations

import re
import unicodedata

RESET, BOLD, DIM, CYAN = "\x1b[0m", "\x1b[1m", "\x1b[2m", "\x1b[36m"
_OPENING = re.compile(r"\s{0,3}(#{0,6}|`{0,2}|[-*+]?)$")
_HEADING = re.compile(r"\s{0,3}#{1,6} ")
_ANSI_OR_CHAR = re.compile(r"(\x1b\[[0-9;]*m)|(.)", re.DOTALL)
_BULLET = re.compile(r"\s*([-*+]|\d+[.)])$")


class MarkdownStream:
    """Turns chunks of Markdown into terminal text, whatever the chunk boundaries are.

    It styles headings, bold, inline code and code fences, wraps prose between words, and leaves
    the rest as written.
    """

    def __init__(self, width: int = 0) -> None:
        self._wrap = _Wrapper(width)
        self._reset()

    def _reset(self) -> None:
        self._line = ""  # the start of a line, until it is clear what it is
        self._opening = True
        self._fence = False
        self._bold = False
        self._code = False
        self._heading = False
        self._star = False  # one asterisk seen, maybe half of a bold marker

    def feed(self, text: str) -> str:
        # Code keeps its line breaks, so only prose goes through the wrapper.
        return "".join(self._wrap.feed(self._char(char), keep=self._fence) for char in text)

    def close(self) -> str:
        """Whatever is still held back, with styles switched off."""
        fence = self._line.strip().startswith("```")
        rest = "" if fence else self._line + ("*" if self._star else "")
        styled = self._fence or self._bold or self._code or self._heading
        self._reset()
        return self._wrap.feed(rest) + self._wrap.close() + (RESET if styled else "")

    def _char(self, char: str) -> str:
        if not self._opening:
            return self._inline(char)
        self._line += char
        if self._line.strip().startswith("```"):
            if char != "\n":
                return ""  # swallow the fence and its language tag
            self._line = ""
            self._fence = not self._fence
            return CYAN if self._fence else RESET
        if char != "\n" and _OPENING.fullmatch(self._line):
            return ""
        return self._start_line()

    def _start_line(self) -> str:
        line, self._line, self._opening = self._line, "", False
        if not self._fence and (heading := _HEADING.match(line)):
            self._heading = True
            return BOLD + "".join(map(self._inline, line[heading.end() :]))
        return "".join(map(self._inline, line))

    def _inline(self, char: str) -> str:
        if char == "\n":
            styled = self._bold or self._code or self._heading
            out = ("*" if self._star else "") + (RESET if styled else "") + "\n"
            self._bold = self._code = self._heading = self._star = False
            self._opening = True
            return out
        if self._fence:
            return char
        if char == "`":
            self._code = not self._code
            return self._flush_star() + (CYAN if self._code else self._base())
        if self._code:
            return char
        if char == "*":
            if not self._star:
                self._star = True
                return ""
            self._star = False
            self._bold = not self._bold
            return BOLD if self._bold else self._base()
        return self._flush_star() + char

    def _flush_star(self) -> str:
        star, self._star = "*" if self._star else "", False
        return star

    def _base(self) -> str:
        return RESET + (BOLD if self._bold or self._heading else "")


class _Wrapper:
    """Breaks lines between words. Escape sequences travel with the word they touch."""

    def __init__(self, width: int) -> None:
        self.width = width
        self._column = 0
        self._indent = 0
        self._gap = ""
        self._word = ""
        self._word_width = 0

    def feed(self, text: str, *, keep: bool = False) -> str:
        if not self.width:
            return text
        out = []
        for style, char in _ANSI_OR_CHAR.findall(text):
            if style:
                self._word += style
            elif char == "\n":
                out.append(self._place() + "\n")
                self._column = self._indent = 0
            elif char == " " and not keep:
                out.append(self._place())
                self._gap += " "
            else:
                self._word += char
                self._word_width += 2 if unicodedata.east_asian_width(char) in "WF" else 1
                if keep:
                    out.append(self._place(wrap=False))
        return "".join(out)

    def close(self) -> str:
        rest = self._place()
        self._column = self._indent = 0
        self._gap = ""
        return rest

    def _place(self, *, wrap: bool = True) -> str:
        """Put the finished word on this line, or on the next one if it does not fit."""
        if not self._word:
            return ""
        gap, word, width = self._gap, self._word, self._word_width
        self._gap, self._word, self._word_width = "", "", 0
        if wrap and width and self._column and self._column + len(gap) + width > self.width:
            self._column = self._indent + width
            return "\n" + " " * self._indent + word
        if _BULLET.fullmatch(" " * self._column + gap + word) and not self._column:
            self._indent = len(gap) + width + 1  # continue list items under their text
        self._column += len(gap) + width
        return gap + word
