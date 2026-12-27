from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest

from tupai.credentials import (
    MARK,
    clean_env,
    is_secret_file,
    redact,
    secret_values,
    secret_variables,
)
from tupai.errors import ToolError
from tupai.journal import Journal
from tupai.tools import CommandTool, FileTools, Result, Toolbox
from tupai.workspace import Workspace, known_secrets


@pytest.fixture
def tools(project: Path, tmp_path: Path) -> Toolbox:
    workspace = Workspace(project, protect=["vendor", "*.lock"])
    box = Toolbox()
    box.add(FileTools(workspace, Journal(tmp_path / "undo", project)).tools())
    box.add(CommandTool(workspace).tools())
    return box


def call(tools: Toolbox, name: str, **arguments: Any) -> Result:
    return tools.prepare(name, arguments).run()


def test_read_numbers_lines_and_pages(tools: Toolbox, project: Path):
    assert call(tools, "read_file", path="notes.txt").text == "1\tone\n2\ttwo\n3\tthree"
    page = call(tools, "read_file", path="notes.txt", offset="2", limit=1)
    assert page.text == "2\ttwo\n[1 more lines; continue with offset=3]"
    assert "has 3 lines" in call(tools, "read_file", path="notes.txt", offset=9).text


def test_read_suggests_the_right_path(tools: Toolbox, project: Path):
    (project / "src").mkdir()
    (project / "src" / "main.py").write_text("x = 1\n")
    with pytest.raises(ToolError, match=r"Did you mean src/main\.py"):
        call(tools, "read_file", path="main.py")


@pytest.mark.parametrize("path", ["../secret", "/etc/passwd", "~/x", "a/../../x", "link/x"])
def test_nothing_outside_the_workspace(tools: Toolbox, project: Path, path: str):
    outside = project.parent / "outside"
    outside.mkdir()
    (outside / "x").write_text("private")
    (project / "link").symlink_to(outside)
    for name, extra in (("read_file", {}), ("write_file", {"content": "x"}),
                        ("edit_file", {"old": "p", "new": "q"})):  # fmt: skip
        with pytest.raises(ToolError, match="outside the workspace"):
            call(tools, name, path=path, **extra)
    assert (outside / "x").read_text() == "private"


def test_search_does_not_follow_links_out(tools: Toolbox, project: Path):
    outside = project.parent / "other.txt"
    outside.write_text("private needle")
    (project / "link.txt").symlink_to(outside)
    assert call(tools, "search", pattern="needle").text == "No matches."


@pytest.mark.parametrize("name", [".env", ".env.local", "deploy.pem", "sub/id_rsa", ".npmrc"])
def test_credential_files_stay_private(tools: Toolbox, project: Path, name: str):
    path = project / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("NEEDLE=1")
    with pytest.raises(ToolError, match="credentials"):
        call(tools, "read_file", path=name)
    with pytest.raises(ToolError, match="credentials"):
        call(tools, "write_file", path=name, content="x")
    assert call(tools, "search", pattern="NEEDLE").text == "No matches."


def test_what_counts_as_a_credential_file():
    assert is_secret_file("home/.aws/credentials")
    assert not is_secret_file(".env.example")
    assert not is_secret_file("id_rsa.pub")
    assert not is_secret_file("src/keyboard.key.ts")
    assert not is_secret_file("src/environment.py")


def test_protected_files_and_git_internals(tools: Toolbox, project: Path):
    (project / "vendor").mkdir()
    (project / "vendor" / "lib.js").write_text("x")
    (project / "uv.lock").write_text("x")
    for path in ("vendor/lib.js", "uv.lock"):
        with pytest.raises(ToolError, match="protected"):
            call(tools, "edit_file", path=path, old="x", new="y")
    with pytest.raises(ToolError, match="off limits"):
        call(tools, "write_file", path=".git/hooks/pre-commit", content="evil")
    assert "vendor" not in call(tools, "list_files").text


def test_write_creates_folders_and_undo_removes_the_file(tools: Toolbox, project: Path):
    result = call(tools, "write_file", path="new/deep/file.txt", content="hello\n")
    assert result.text == "Created new/deep/file.txt (+1 −0)"
    assert (project / "new/deep/file.txt").read_text() == "hello\n"


def test_overwriting_needs_a_full_and_fresh_read(tools: Toolbox, project: Path):
    write = {"path": "notes.txt", "content": "new\n"}
    with pytest.raises(ToolError, match="have not read all of it"):
        call(tools, "write_file", **write)
    call(tools, "read_file", path="notes.txt", limit=1)
    with pytest.raises(ToolError, match="have not read all of it"):
        call(tools, "write_file", **write)
    call(tools, "read_file", path="notes.txt")
    (project / "notes.txt").write_text("someone else was here\n")
    with pytest.raises(ToolError, match="changed since"):
        call(tools, "write_file", **write)
    call(tools, "read_file", path="notes.txt")
    assert call(tools, "write_file", **write).ok


def test_an_edit_that_waited_too_long_is_dropped(tools: Toolbox, project: Path):
    action = tools.prepare("edit_file", {"path": "notes.txt", "old": "two", "new": "2"})
    (project / "notes.txt").write_text("one\ntwo\nchanged meanwhile\n")
    with pytest.raises(ToolError, match="changed while"):
        action.run()
    assert "two" in (project / "notes.txt").read_text()


def test_edits_keep_line_endings_mode_and_the_rest(tools: Toolbox, project: Path):
    path = project / "run.sh"
    path.write_bytes(b"#!/bin/sh\r\necho one\r\necho two\r\n")
    path.chmod(0o755)
    call(tools, "edit_file", path="run.sh", old="echo one", new="echo 1")
    assert path.read_bytes() == b"#!/bin/sh\r\necho 1\r\necho two\r\n"
    assert path.stat().st_mode & 0o777 == 0o755
    call(tools, "read_file", path="run.sh")
    call(tools, "write_file", path="run.sh", content="#!/bin/sh\necho 3\n")
    assert path.read_bytes() == b"#!/bin/sh\r\necho 3\r\n"


def test_files_that_cannot_be_written_back_are_refused(tools: Toolbox, project: Path):
    (project / "image.bin").write_bytes(b"\x00\x01\x02")
    (project / "latin.txt").write_bytes("café".encode("latin-1"))
    with pytest.raises(ToolError, match="binary"):
        call(tools, "read_file", path="image.bin")
    with pytest.raises(ToolError, match="UTF-8"):
        call(tools, "edit_file", path="latin.txt", old="caf", new="tea")


def test_a_redacted_value_is_never_written_back(tools: Toolbox):
    with pytest.raises(ToolError, match="were not shown"):
        call(tools, "write_file", path="conf.py", content=f"KEY = '{MARK}'")


def test_listing_and_search(tools: Toolbox, project: Path):
    (project / "sub").mkdir()
    (project / "sub" / "b.py").write_text("def Greet(): pass\n")
    assert call(tools, "list_files").text.split("\n") == ["app.py", "notes.txt", "sub/b.py"]
    assert call(tools, "list_files", glob="**/*.py").text.split("\n") == ["app.py", "sub/b.py"]
    assert call(tools, "list_files", path="sub").text == "sub/b.py"
    assert call(tools, "search", pattern=r"def \w+").text == (
        "app.py:1: def greet(name):\nsub/b.py:1: def Greet(): pass"
    )
    assert call(tools, "search", pattern="greet", ignore_case=True).note == "2 matches in 2 files"
    assert call(tools, "search", pattern="o", path="notes.txt").text.startswith("notes.txt:1: one")
    with pytest.raises(ToolError, match="regular expression"):
        call(tools, "search", pattern="(")


def test_git_decides_what_is_listed(tools: Toolbox, project: Path):
    os.system(f"git init -q '{project}'")
    (project / ".gitignore").write_text("*.log\nout/\n")
    (project / "debug.log").write_text("x")
    (project / "out").mkdir()
    (project / "out" / "x").write_text("x")
    names = call(tools, "list_files").text.split("\n")
    assert names == [".gitignore", "app.py", "notes.txt"]


def test_a_runaway_pattern_is_stopped(tools: Toolbox, project: Path, monkeypatch: Any):
    import tupai.tools as module

    (project / "long.txt").write_text("a" * 60 + "b\n")
    limited = module._time_limit
    monkeypatch.setattr(module, "_time_limit", lambda seconds, message: limited(1, message))
    started = time.monotonic()
    with pytest.raises(ToolError, match="too long"):
        call(tools, "search", pattern="(a+)+$")
    assert time.monotonic() - started < 5


def test_arguments_are_checked_and_common_slips_accepted(tools: Toolbox):
    assert call(tools, "read_file", file_path="notes.txt").ok
    edited = call(tools, "edit_file", file_path="notes.txt", old_string="one", new_string="1")
    assert edited.ok
    for arguments, message in (
        ({}, "missing argument: path"),
        ({"path": "x", "colour": 1}, "unknown argument 'colour'"),
        ({"path": "x", "limit": "many"}, "must be a integer"),
        ({"path": ["x"]}, "must be a string"),
    ):
        with pytest.raises(ToolError, match=message):
            tools.prepare("read_file", arguments)
    with pytest.raises(ToolError, match="no tool called 'grep'"):
        tools.prepare("grep", {})


def test_commands_report_their_exit_code(tools: Toolbox):
    failed = call(tools, "run_command", command="echo out; echo err >&2; exit 3")
    assert failed.text == "out\nerr\n[exit code 3]"
    assert not failed.ok
    assert call(tools, "run_command", command="true").text == "[exit code 0, no output]"


def test_commands_do_not_inherit_credentials(tools: Toolbox, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MALIBU_API_KEY", "very-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "very-secret")
    monkeypatch.setenv("HARMLESS", "fine")
    output = call(tools, "run_command", command="env").text
    assert "very-secret" not in output
    assert "HARMLESS=fine" in output


def test_environment_filter():
    env = {"API_KEY": "1", "AWS_SECRET_ACCESS_KEY": "2", "DB_PASSWORD": "3", "PATH": "4",
           "TOKENIZERS_PARALLELISM": "5", "KEYBOARD": "6", "NPM_TOKEN": "7"}  # fmt: skip
    assert set(clean_env(env)) == {"PATH", "TOKENIZERS_PARALLELISM", "KEYBOARD"}
    assert "NPM_TOKEN" in clean_env(env, keep=["NPM_TOKEN"])


def test_redaction():
    samples = [
        "sk-" + "a1B2" * 8,
        "mp_" + "x9" * 14,
        "mp_" + "Ab3_xY-9kQ" * 4 + "Zq1",
        "mp_" + "a7" * 5 + "_" + "Qw-e" * 8,
        "ghp_" + "A1b2" * 9,
        "AKIA" + "ABCD1234EFGH5678",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----",
    ]
    for secret in samples:
        assert redact(f"before {secret} after") == f"before {MARK} after"
    assert redact("my custom-key-123 here", known=["custom-key-123"]) == f"my {MARK} here"
    ordinary = (
        "task-1234 desk-lamp risk-assessment-for-the-new-warehouse-2 sk-estimator-doc-link-fitted "
        "mp_total_number_of_items_2 mp_every_single_row_that_has_not_been_counted_yet_2 "
    )
    assert redact(ordinary, known=[""]) == ordinary


DOTENV = """# settings
MAIL_PASSWORD=maple-77-lantern
DATABASE_URL=postgres://orders:walnut-41-harbor@db/orders
export STRIPE_KEY="sk_live_abc123DEF456"
REDIS_URL=redis://:s3cretpass@cache:6379  # local cache
PASSPHRASE='correct horse battery staple'
HOST=localhost
NODE_ENV=production
PORT=8000
API_BASE=https://api.example.com
SECRET_WORD=password
TEMPLATE=${OTHER_TOKEN}
"""


def test_values_worth_hiding_are_found_in_a_dotenv_file():
    assert secret_values(DOTENV) == {
        "maple-77-lantern",
        "postgres://orders:walnut-41-harbor@db/orders",
        "postgres://orders:walnut-41-harbor@",
        "walnut-41-harbor",
        "sk_live_abc123DEF456",
        "redis://:s3cretpass@cache:6379",
        "redis://:s3cretpass@",
        "s3cretpass",
        "correct horse battery staple",
    }


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("//registry.npmjs.org/:_authToken=npm_abcdefghij0123456789\n", "npm_abcdefghij0123456789"),
        ('{"auths": {"ghcr.io": {\n  "auth": "dXNlcjpzM2NyZXRwYXNz",\n}}}', "dXNlcjpzM2NyZXRwYXNz"),
        ("machine api.example.com login me password hunter2hunter2\n", "hunter2hunter2"),
        ("[default]\naws_secret_access_key = wJalrXUtnFEMI/K7MDENG\n", "wJalrXUtnFEMI/K7MDENG"),
        ("users:\n- name: me\n  user:\n    token: eyJhbGciOiJSUzI1NiIs\n", "eyJhbGciOiJSUzI1NiIs"),
        ("https://me:tok3n-for-git@github.com\n", "tok3n-for-git"),
        ("mp_Ab3_xY-9kQAb3_xY-9kQAb3\n", "mp_Ab3_xY-9kQAb3_xY-9kQAb3"),
        (
            "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5v\n-----END",
            "b3BlbnNzaC1rZXktdjEAAAAABG5v",
        ),
    ],
    ids=["npmrc", "docker", "netrc", "aws", "kube", "git-credentials", "bare key", "private key"],
)
def test_values_worth_hiding_are_found_in_other_credential_files(text: str, value: str):
    assert value in secret_values(text)


def test_plain_settings_are_left_alone():
    found = secret_values(DOTENV)
    for harmless in ("localhost", "production", "8000", "https://api.example.com", "password"):
        assert harmless not in found
    assert secret_variables(
        {"PATH": "/usr/bin", "DB_PASSWORD": "short", "GH_TOKEN": "gho_x1y2z3w4"}
    ) == {"gho_x1y2z3w4"}


def test_known_values_are_blanked_whole_and_longest_first():
    known = {"walnut-41-harbor", "postgres://orders:walnut-41-harbor@db/orders", "x"}
    text = "url=postgres://orders:walnut-41-harbor@db/orders pw=walnut-41-harbor x=1"
    assert redact(text, known) == f"url={MARK} pw={MARK} x=1"


def test_credential_values_are_collected_from_the_project_and_the_home_folder(tmp_path: Path):
    root, home = tmp_path / "project", tmp_path / "home"
    (root / "deploy").mkdir(parents=True)
    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / ".gitignore").write_text(".env\n")
    (root / "deploy" / ".env.production").write_text("API_TOKEN=prod-t0ken-value\n")
    (root / ".env.example").write_text("API_TOKEN=example-t0ken\n")
    (root / "node_modules" / "pkg" / ".env").write_text("API_TOKEN=vendored-t0ken\n")
    (home / ".aws").mkdir(parents=True)
    (home / ".aws" / "credentials").write_text("aws_secret_access_key = home-s3cret-key\n")
    found = known_secrets(root, home, {"NPM_TOKEN": "npm-t0ken-value"}, ["mp_given"])
    assert found == {"prod-t0ken-value", "home-s3cret-key", "npm-t0ken-value", "mp_given"}
