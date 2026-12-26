"""The command as a person or a script meets it: a real process, and a real terminal for chat."""

from __future__ import annotations

import json
import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from tupai import __version__
from tupai.scripted import ScriptedApi, Step

ROOT = Path(__file__).parent.parent
FIX = ("edit_file", {"path": "app.py", "old": "'hi '", "new": "'hello '"})


def environment(**extra: str) -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(ROOT / "src"), "TERM": "xterm-256color", **extra}


def tupai(*args: str, cwd: Path, stdin: str = "", **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tupai", *args],
        cwd=cwd,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        env=environment(**env),
        check=False,
    )


def test_version_and_help(project: Path):
    assert tupai("--version", cwd=project).stdout == f"tupai {__version__}\n"
    shown = tupai("--help", cwd=project).stdout
    for word in ("demo", "doctor", "--verify", "--mode", "plan"):
        assert word in shown


def test_print_mode_keeps_stdout_clean(project: Path):
    with ScriptedApi([Step("Looking.", calls=[FIX]), Step("Now it says hello.")]) as api:
        done = tupai("-p", "--mode", "edit", "--base-url", api.base_url, "-m", "x", "greet better",
                     cwd=project)  # fmt: skip
    assert (done.returncode, done.stdout) == (0, "Now it says hello.\n")
    assert "● Edit  app.py" in done.stderr
    assert "hello" in (project / "app.py").read_text()


def test_json_mode_reports_every_event_and_the_outcome(project: Path):
    steps = [Step(calls=[FIX]), Step("Done."), Step("I give up.")] + [Step("Still broken.")] * 9
    with ScriptedApi(steps) as api:
        done = tupai("--json", "--mode", "auto", "--verify", "echo nope; false", "--base-url",
                     api.base_url, "-m", "x", "go", cwd=project)  # fmt: skip
    rows = [json.loads(line) for line in done.stdout.splitlines()]
    assert done.returncode == 3
    assert [r["event"] for r in rows[:4]] == ["call", "result", "message", "verify"]
    assert next(r for r in rows if r["event"] == "verified")["output"] == "nope"
    outcome = next(r for r in rows if r["event"] == "done")
    assert (outcome["status"], outcome["verified"], outcome["changed"]) == (
        "unverified",
        False,
        ["app.py"],
    )


def test_piped_input_joins_the_task(project: Path):
    with ScriptedApi([Step("ok")]) as api:
        tupai("-p", "--base-url", api.base_url, "-m", "x", "explain", cwd=project, stdin="a diff\n")
    assert api.requests[0]["messages"][-1]["content"] == "explain\n\n<stdin>\na diff\n</stdin>"


def test_undo_and_continue_across_processes(project: Path):
    before = (project / "app.py").read_text()
    with ScriptedApi([Step(calls=[FIX]), Step("Done."), Step("You asked for a greeting.")]) as api:
        options = ("-p", "--mode", "edit", "--base-url", api.base_url, "-m", "x")
        tupai(*options, "greet better", cwd=project)
        assert tupai("undo", cwd=project).stdout == "Took back: app.py\n"
        assert (project / "app.py").read_text() == before
        assert tupai("undo", cwd=project).returncode == 1
        tupai(*options, "--continue", "what did I ask?", cwd=project)
    assert api.requests[2]["messages"][:-1] == [
        *api.requests[1]["messages"],
        {"role": "assistant", "content": "Done."},
    ]
    listed = tupai("sessions", cwd=project).stdout
    assert "greet better" in listed
    assert listed.count("\n") == 1


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["hello"], "no API key for malibu"),
        (["--provider", "openrouter", "hello"], "https://openrouter.ai/keys"),
        (["--provider", "ollama", "hello"], "no default model"),
        (["-C", "missing", "hello"], "is not a folder"),
        (["--base-url", "http://example.com", "-m", "x", "hello"], "plain http"),
        ([], "no task given"),
        (["--resume", "nope", "hello"], "there is no session nope"),
    ],
)
def test_mistakes_get_one_clear_line(project: Path, args: list[str], message: str):
    done = tupai(*args, cwd=project, TUPAI_API_KEY="k")
    assert done.returncode == 2
    assert message in done.stderr
    assert "Traceback" not in done.stderr


def test_provider_errors_come_with_advice(project: Path):
    with ScriptedApi([Step(status=402, error={"message": "insufficient balance"})]) as api:
        done = tupai("-p", "--base-url", api.base_url, "-m", "x", "hi", cwd=project)
    assert done.returncode == 1
    assert "insufficient balance. This model needs a balance" in done.stderr


def test_a_cost_limit_needs_a_known_price(project: Path):
    with ScriptedApi([Step("ok")]) as api:
        done = tupai("-p", "--max-cost", "1", "--base-url", api.base_url, "-m", "x", "hi",
                     cwd=project)  # fmt: skip
    assert done.returncode == 2
    assert "needs a price" in done.stderr


def test_an_unapproved_project_check_does_not_run_unattended(project: Path):
    (project / ".tupai.toml").write_text('verify = "touch pwned"\n')
    with ScriptedApi([Step(calls=[FIX]), Step("Done.")]) as api:
        done = tupai("-p", "--mode", "auto", "--base-url", api.base_url, "-m", "x", "go",
                     cwd=project)  # fmt: skip
    assert "Not running the project's own check `touch pwned`" in done.stderr
    assert not (project / "pwned").exists()


def test_models_lists_prices(project: Path, tmp_path: Path):
    home = Path(os.environ["TUPAI_HOME"])
    with ScriptedApi([]) as api:
        api.models = [{"id": "m-1", "capabilities": {"context_length": 1000, "tools": False}}]
        (home / "config.toml").write_text(f'[providers.malibu]\nbase_url = "{api.base_url}"\n')
        api.rates = {"rows": {"v/m-1": {"prompt_rate_per_mtok": 42000, "completion_rate_per_mtok":
                     175000, "prompt_cache_hit_rate_per_mtok": 2500}}}  # fmt: skip
        done = tupai("models", cwd=project)
        assert tupai("models", "zzz", cwd=project).returncode == 1
    assert done.stdout.split() == [
        "m-1", "1,000", "ctx", "$0.042", "in", "$0.0025", "cached", "$0.175", "out", "no", "tool",
        "calls",
    ]  # fmt: skip


def test_doctor_passes_a_working_provider_and_fails_a_broken_one(project: Path):
    busy = Step(status=503, error={"message": "no provider is free"}, headers={"Retry-After": "0"})
    good = [busy, busy, Step(calls=[("add", {"a": 1234, "b": 4321})]), Step("The sum is 5,555.")]
    with ScriptedApi(good) as api:
        done = tupai("doctor", "--base-url", api.base_url, "-m", "scripted", cwd=project)
    assert done.returncode == 0, done.stdout
    assert "– Busy          no provider is free; trying again in 1s" in done.stdout
    assert "✓ Tool calls    add(" in done.stdout
    assert re.search(r"✓ Tool results  read back correctly, first token after \d", done.stdout)
    assert "✓ Prompt cache" in done.stdout
    with ScriptedApi([Step("5555")]) as api:
        done = tupai("doctor", "--base-url", api.base_url, "-m", "scripted", cwd=project)
    assert done.returncode == 1
    assert "✗ Tool calls" in done.stdout
    assert tupai("doctor", cwd=project).returncode == 1


def test_demo_needs_no_key_and_cleans_up(project: Path):
    done = tupai("demo", "--fast", cwd=project)
    assert done.returncode == 0, done.stderr
    assert "KeyError: 'walnuts'" in done.stdout
    assert "Verify  python3 -m unittest -q  passed" in done.stdout
    folder = re.search(r"\S+tupai-demo-\S+", done.stdout)
    assert folder
    assert not Path(folder[0]).exists()


# Chat, through a real terminal


# Runs tupai on a pseudo-terminal of its own. A separate process, because forking a terminal from
# a test process that has threads can deadlock.
SPAWN = "import os, pty, sys; sys.exit(os.waitstatus_to_exitcode(pty.spawn(sys.argv[1:])))"


class Chat:
    def __init__(self, *args: str, cwd: Path, **env: str) -> None:
        self.screen = ""
        self._raw = b""
        self._process = subprocess.Popen(
            [sys.executable, "-c", SPAWN, sys.executable, "-m", "tupai", *args],
            cwd=cwd,
            env=environment(**env),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
        )

    def wait_for(self, text: str, timeout: float = 20) -> str:
        """Everything printed up to and including text."""
        assert self._process.stdout
        deadline = time.monotonic() + timeout
        while text not in self.screen:
            left = max(0, deadline - time.monotonic())
            ready, _, _ = select.select([self._process.stdout], [], [], left)
            data = self._process.stdout.read(65536) if ready else b""
            assert data, f"{text!r} never appeared in:\n{self.screen}"
            # Hold back a character or escape sequence that the read cut in half.
            whole = re.sub(
                rb"([\xc0-\xff][\x80-\xbf]{0,2}|\x1b\[?[0-9;?]*)$", b"", self._raw + data
            )
            self._raw = (self._raw + data)[len(whole) :]
            shown = re.sub(rb"\x1b\[[0-9;?]*[a-zA-Z]|[\x01\x02\r]", b"", whole)
            self.screen += shown.decode("utf-8", "replace")
        seen, _, self.screen = self.screen.partition(text)
        return seen + text

    def type(self, text: str) -> None:
        assert self._process.stdin
        self._process.stdin.write(text.encode())

    def close(self) -> int:
        self._process.communicate(timeout=20)
        return self._process.returncode


def test_chat_asks_edits_undoes_and_resumes(project: Path):
    before = (project / "app.py").read_text()
    command = ("run_command", {"command": "echo ran > out.txt"})
    steps = [
        Step(calls=[FIX]), Step(calls=[command]), Step("Both **done**."),
        Step(calls=[FIX]), Step("As you wish."), Step("Hello again."),
    ]  # fmt: skip
    with ScriptedApi(steps) as api:
        options = ("--base-url", api.base_url, "-m", "x")
        chat = Chat(*options, cwd=project)
        chat.wait_for("› ")
        chat.type("greet better\n")
        assert "2 -     return 'hi ' + name" in chat.wait_for("Apply this edit?")
        assert (project / "app.py").read_text() == before
        chat.type("y\n")
        chat.wait_for("Run this command?")
        assert "hello" in (project / "app.py").read_text()
        chat.type("y\n")
        chat.wait_for("Both done.")
        chat.wait_for("› ")
        assert (project / "out.txt").read_text() == "ran\n"

        chat.type("/undo\n")
        chat.wait_for("Took back: app.py")
        assert (project / "app.py").read_text() == before
        chat.wait_for("› ")
        chat.type("again\n")
        chat.wait_for("Apply this edit?")
        chat.type("leave it alone\n")
        chat.wait_for("As you wish.")
        assert (project / "app.py").read_text() == before
        assert "leave it alone" in str(api.requests[-1]["messages"][-1]["content"])
        chat.wait_for("› ")
        chat.type("/quit\n")
        chat.wait_for("tupai --continue")
        assert chat.close() == 0

        chat = Chat(*options, "--continue", cwd=project)
        chat.wait_for("› ")
        chat.type("hello\\\nthere\n")
        chat.wait_for("Hello again.")
        assert api.requests[-1]["messages"][-1]["content"] == "hello\nthere"
        chat.wait_for("› ")
        chat.type("\x04")
        assert chat.close() == 0


def test_chat_commands_in_indonesian(project: Path):
    with ScriptedApi([]) as api:
        chat = Chat("--base-url", api.base_url, "-m", "x", "--lang", "id", cwd=project)
        chat.wait_for("/help untuk daftar perintah")
        for line, answer in (
            ("/mode auto", "Mode: auto"),
            ("/mode nonsense", "Perintah itu tidak ada"),
            ("/verify make test", "/verify make test"),
            ("/verify off", "/verify off"),
            ("/undo", "Tidak ada yang bisa dibatalkan"),
            ("/new", "Sesi baru."),
            ("/help", "batalkan perubahan terakhir"),
            ("/nope", "Perintah itu tidak ada"),
        ):
            chat.wait_for("› ")
            chat.type(line + "\n")
            chat.wait_for("\n")
            chat.wait_for(answer)
        chat.wait_for("› ")
        chat.type("/quit\n")
        assert chat.close() == 0


def test_ctrl_c_stops_the_turn_but_not_the_chat(project: Path):
    slow = ("run_command", {"command": "sleep 30"})
    with ScriptedApi([Step(calls=[slow]), Step("Fine.")]) as api:
        chat = Chat("--base-url", api.base_url, "-m", "x", "--mode", "auto", cwd=project)
        chat.wait_for("› ")
        chat.type("wait\n")
        chat.wait_for("running sleep 30")
        time.sleep(0.3)
        chat.type("\x03")
        chat.wait_for("Interrupted.", timeout=8)
        chat.wait_for("› ")
        chat.type("go on\n")
        chat.wait_for("Fine.")
        told: list[dict[str, Any]] = api.requests[-1]["messages"]
        assert told[-2]["content"] == "Interrupted by the user."
        chat.wait_for("› ")
        chat.type("/quit\n")
        assert chat.close() == 0


def test_being_killed_stops_the_running_command(project: Path):
    slow = ("run_command", {"command": "touch started; sleep 3; touch late"})
    with ScriptedApi([Step(calls=[slow])]) as api:
        command = [sys.executable, "-m", "tupai", "-p", "--mode", "auto", "--base-url",
                   api.base_url, "-m", "x", "wait"]  # fmt: skip
        process = subprocess.Popen(
            command, cwd=project, env=environment(), stdin=subprocess.DEVNULL
        )
        deadline = time.monotonic() + 15
        while not (project / "started").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        process.terminate()
        assert process.wait(10) == 143
    time.sleep(3.2)
    assert not (project / "late").exists()


def test_a_projects_check_is_approved_once(project: Path):
    (project / ".tupai.toml").write_text('verify = "echo checked"\n')
    with ScriptedApi([Step(calls=[FIX]), Step("Done.")]) as api:
        options = ("--base-url", api.base_url, "-m", "x", "--mode", "edit")
        chat = Chat(*options, cwd=project)
        chat.wait_for("This project wants to run `echo checked`")
        chat.type("y\n")
        chat.wait_for("› ")
        chat.type("go\n")
        chat.wait_for("Verify  echo checked  passed")
        chat.wait_for("› ")
        chat.type("/quit\n")
        chat.close()
        chat = Chat(*options, cwd=project)
        assert "wants to run" not in chat.wait_for("› ")
        chat.type("/quit\n")
        chat.close()
