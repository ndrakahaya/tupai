from __future__ import annotations

import os
import time
from pathlib import Path

from tupai import shell


def run(command: str, cwd: Path, timeout: float = 20) -> shell.Finished:
    return shell.run(command, cwd, timeout=timeout, env=dict(os.environ))


def test_timeout_stops_the_whole_process_tree(tmp_path: Path):
    started = time.monotonic()
    done = run("(sleep 2; touch late) & echo started; sleep 30", tmp_path, timeout=0.5)
    assert time.monotonic() - started < 5
    assert done.stopped == "timed out after 0.5s"
    assert not done.ok
    assert done.output == "started"
    time.sleep(2.2)
    assert not (tmp_path / "late").exists()


def test_background_processes_do_not_outlive_the_command(tmp_path: Path):
    started = time.monotonic()
    done = run("(sleep 1.5; touch late) & echo ok", tmp_path)
    assert done.ok
    assert time.monotonic() - started < 1.4
    time.sleep(1.8)
    assert not (tmp_path / "late").exists()


def test_long_output_keeps_its_start_and_end(tmp_path: Path):
    done = run("seq 1 100000", tmp_path)
    assert done.output.startswith("1\n2\n3\n")
    assert done.output.endswith("99999\n100000")
    assert "bytes left out" in done.output
    assert len(done.output) < shell.SHOWN + 200


def test_endless_output_is_stopped(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(shell, "MAX_OUTPUT", 1024 * 1024)
    done = run("yes", tmp_path)
    assert "of output" in done.stopped


def test_commands_get_no_input_and_no_terminal(tmp_path: Path):
    assert run("read line; echo got:$line", tmp_path).output == "got:"
    assert run("test -t 1 && echo tty || echo plain; echo $TERM", tmp_path).output == "plain\ndumb"


def test_output_is_cleaned():
    raw = b"\x1b[31mred\x1b[0m\r\n10%\r50%\r100%\nbell\x07 \xff\n"
    assert shell.clean(raw) == "red\n100%\nbell \ufffd"


def test_gist_is_the_end_that_matters():
    done = shell.Finished(1, "a\nb\nTraceback\n  x = y\nKeyError: 'y'\n\n------\nFAILED\n", 0.1)
    assert done.gist == "Traceback\n  x = y\nKeyError: 'y'\nFAILED"
