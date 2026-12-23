"""Running commands: bounded in time and output, with nothing left behind."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO

SHOWN = 16_000
MAX_OUTPUT = 64 * 1024 * 1024
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Keep tools from paging, colouring, or waiting for a password nobody will type.
_QUIET = {
    "TERM": "dumb",
    "NO_COLOR": "1",
    "PAGER": "cat",
    "GIT_PAGER": "cat",
    "GIT_EDITOR": "true",
    "GIT_TERMINAL_PROMPT": "0",
    "PYTHONUNBUFFERED": "1",
}


@dataclass(frozen=True, slots=True)
class Finished:
    exit_code: int
    output: str
    seconds: float
    stopped: str = ""  # why tupai ended it early, if it did

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.stopped

    @property
    def gist(self) -> str:
        """The last few lines that say something, which is where errors usually are."""
        lines = [line for line in self.output.split("\n") if re.search(r"\w", line)]
        return "\n".join(lines[-4:])


def run(command: str, cwd: Path, *, timeout: float, env: Mapping[str, str]) -> Finished:
    """Run a shell command to its end, then stop anything it left in the background."""
    shell = shutil.which("bash") or "/bin/sh"
    started = time.monotonic()
    # A file, not a pipe: a background child holding a pipe open would block the read forever.
    with tempfile.TemporaryFile() as sink:
        process = subprocess.Popen(
            [shell, "-c", command],
            cwd=cwd,
            env={**env, **_QUIET},
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        stopped = ""
        try:
            while process.poll() is None:
                if time.monotonic() - started > timeout:
                    stopped = f"timed out after {timeout:g}s"
                    break
                if os.fstat(sink.fileno()).st_size > MAX_OUTPUT:
                    stopped = f"stopped after {MAX_OUTPUT // 1024 // 1024} MB of output"
                    break
                try:
                    process.wait(0.1)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            _stop_group(process)
        return Finished(process.returncode, _read(sink), time.monotonic() - started, stopped)


def _stop_group(process: subprocess.Popen[bytes]) -> None:
    for kill, grace in ((signal.SIGTERM, 1.0), (signal.SIGKILL, 5.0)):
        try:
            os.killpg(process.pid, kill)
        except (ProcessLookupError, PermissionError):
            break
        try:
            process.wait(grace)
        except subprocess.TimeoutExpired:
            continue
    process.wait()


def _read(sink: IO[bytes]) -> str:
    size = sink.seek(0, os.SEEK_END)
    head, tail = SHOWN // 4, SHOWN - SHOWN // 4
    if size <= SHOWN:
        sink.seek(0)
        return clean(sink.read())
    sink.seek(0)
    first = clean(sink.read(head))
    sink.seek(size - tail)
    last = clean(sink.read(tail))
    return f"{first}\n[… {size - SHOWN:,} bytes left out …]\n{last}"


def clean(data: bytes) -> str:
    """Decode output, dropping colours and keeping only the final state of progress bars."""
    text = _ANSI.sub("", data.decode("utf-8", "replace")).replace("\r\n", "\n")
    lines = (line.rstrip("\r").rsplit("\r", 1)[-1] for line in text.split("\n"))
    return _CONTROL.sub("", "\n".join(lines)).strip("\n")
