"""Record `tupai demo` in a pseudo-terminal and draw it as a GIF. Needs Pillow.

    python scripts/record_demo.py assets/demo.gif

Nothing is staged: the frames are what the program printed, at the pace it printed them. The
only input is one "a" (always) at the approval prompt.
"""

from __future__ import annotations

import codecs
import os
import pty
import re
import select
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

COLUMNS, ROWS = 88, 31
FONT_SIZE = 17
FONTS = Path("/usr/share/fonts/truetype/dejavu")
BACKGROUND, TEXT = (22, 32, 27), (236, 230, 216)
FAINT = (124, 126, 116)
COLORS = {31: (232, 116, 97), 32: (150, 194, 110), 33: (229, 181, 84), 36: (120, 190, 180)}
FRAME = 0.08  # seconds; changes that follow faster than this share a frame
TOKEN = re.compile(r"\x1b\[([0-9;?]*)([a-zA-Z])|([\x01\x02])|(.)", re.DOTALL)

Cell = tuple[str, tuple[int, int, int], bool]


def record() -> list[tuple[float, str]]:
    """What the demo prints, with the time each piece arrived."""
    pid, terminal = pty.fork()
    if pid == 0:
        os.environ.update(TERM="xterm-256color", LANG="C.UTF-8", COLUMNS=str(COLUMNS))
        os.environ["LINES"] = str(ROWS)
        os.execvp(sys.executable, [sys.executable, "-m", "tupai", "demo"])
    decode = codecs.getincrementaldecoder("utf-8")("replace").decode
    started, seen, pieces, answer_at = time.monotonic(), "", [], 0.0
    while True:
        if select.select([terminal], [], [], 0.05)[0]:
            try:
                text = decode(os.read(terminal, 65536))
            except OSError:
                break
            if not text:
                break
            pieces.append((time.monotonic() - started, text))
            seen += text
            if "Apply this edit?" in seen and not answer_at:
                answer_at = time.monotonic() + 1.6  # time to read the diff
        if answer_at and time.monotonic() > answer_at:
            os.write(terminal, b"a\n")
            answer_at = float("inf")
    os.waitpid(pid, 0)
    return pieces


class Screen:
    """Just enough of a terminal for what tupai prints."""

    def __init__(self) -> None:
        self.rows: list[list[Cell]] = [[]]
        self.column = 0
        self.color, self.bold = TEXT, False

    def feed(self, text: str) -> None:
        for codes, command, _, char in TOKEN.findall(text):
            if command == "m":
                self._style(codes)
            elif command == "K":
                del self.rows[-1][self.column :]
            elif char == "\r":
                self.column = 0
            elif char == "\n":
                self.rows.append([])
                self.column = 0
            elif char and char >= " ":
                self._put(char)

    def _style(self, codes: str) -> None:
        for code in (int(part or 0) for part in codes.split(";")):
            if code == 0:
                self.color, self.bold = TEXT, False
            elif code == 1:
                self.bold = True
            elif code == 2:
                self.color = FAINT
            elif code in COLORS:
                self.color = COLORS[code]

    def _put(self, char: str) -> None:
        if self.column == COLUMNS:
            self.rows.append([])
            self.column = 0
        row = self.rows[-1]
        row.extend([(" ", TEXT, False)] * (self.column + 1 - len(row)))
        row[self.column] = (char, self.color, self.bold)
        self.column += 1

    def view(self) -> tuple[tuple[Cell, ...], ...]:
        return tuple(tuple(row) for row in self.rows[-ROWS:])


def palette() -> Image.Image:
    """Every colour in use, blended with the background in steps for smooth edges."""
    colors = []
    for color in (TEXT, FAINT, *COLORS.values()):
        for step in range(1, 13):
            pairs = zip(BACKGROUND, color, strict=True)
            colors.append([round(dark + (light - dark) * step / 12) for dark, light in pairs])
    flat = [part for color in [list(BACKGROUND), *colors] for part in color]
    image = Image.new("P", (1, 1))
    image.putpalette(flat + flat[:3] * (256 - len(flat) // 3))
    return image


def draw(view: tuple[tuple[Cell, ...], ...], fonts: list[ImageFont.FreeTypeFont]) -> Image.Image:
    width = round(fonts[0].getlength("M"))
    height = round(FONT_SIZE * 1.42)
    pad = 22
    image = Image.new("RGB", (COLUMNS * width + 2 * pad, ROWS * height + 2 * pad), BACKGROUND)
    canvas = ImageDraw.Draw(image)
    for y, row in enumerate(view):
        for x, (char, color, bold) in enumerate(row):
            if char != " ":
                at = (pad + x * width, pad + y * height)
                # The monospaced font has no Braille, which the spinner is made of.
                font = fonts[2] if "\u2800" <= char <= "\u28ff" else fonts[bold]
                canvas.text(at, char, font=font, fill=color)
    return image


def main() -> None:
    target = Path(sys.argv[1])
    names = ("DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf", "DejaVuSans.ttf")
    fonts = [ImageFont.truetype(str(FONTS / name), FONT_SIZE) for name in names]
    screen, shots = Screen(), []
    screen.feed("$ tupai demo\n")
    for at, text in record():
        screen.feed(text)
        if shots and at - shots[-1][0] < FRAME:
            shots[-1] = (shots[-1][0], screen.view())
        elif not shots or screen.view() != shots[-1][1]:
            shots.append((at, screen.view()))
    ends = [at for at, _ in shots[1:]] + [shots[-1][0] + 5.0]
    frames = [draw(view, fonts) for _, view in shots]
    durations = [
        max(20, round((end - at) * 1000)) for (at, _), end in zip(shots, ends, strict=True)
    ]
    colors = palette()
    flat = [frame.quantize(palette=colors, dither=Image.Dither.NONE) for frame in frames]
    flat[0].save(target, save_all=True, append_images=flat[1:], duration=durations, loop=0)
    size = target.stat().st_size / 1024
    print(f"{target}: {len(frames)} frames, {sum(durations) / 1000:.1f}s, {size:.0f} KB")
    if len(sys.argv) > 2:
        frames[-1].save(sys.argv[2])


if __name__ == "__main__":
    main()
