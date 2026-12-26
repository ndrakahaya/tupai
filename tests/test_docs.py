"""The documentation makes promises. These tests keep them."""

from __future__ import annotations

import ast
import json
import re
import sys
import tomllib
from pathlib import Path

import pytest

from evals import cache, run
from tests.test_cli import tupai
from tupai import __version__
from tupai.api import ChatClient
from tupai.config import Paths, load
from tupai.providers import PRESETS
from tupai.scripted import ScriptedApi, Step

ROOT = Path(__file__).parent.parent
PAGES = sorted([*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), ROOT / "evals/README.md"])


def test_there_are_no_dependencies():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["dependencies"] == []
    allowed = sys.stdlib_module_names | {"tupai"}
    for path in (ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module or ""]
            assert {name.split(".")[0] for name in names} <= allowed, path.name


@pytest.mark.parametrize("page", PAGES, ids=lambda path: path.name)
def test_links_lead_somewhere(page: Path):
    text = re.sub(r"```.*?```", "", page.read_text(), flags=re.DOTALL)
    targets = re.findall(r"\]\(([^)#\s]+)[^)]*\)|src=\"([^\"]+)\"", text)
    for target in filter(None, (a or b for a, b in targets)):
        if not target.startswith("http"):
            assert (page.parent / target).exists(), f"{page.name} links to {target}"


def test_every_flag_in_the_docs_exists(tmp_path: Path):
    known = "".join(
        tupai(*command, "--help", cwd=tmp_path).stdout
        for command in ([], ["demo"], ["doctor"], ["models"], ["sessions"], ["undo"])
    )
    command = re.compile(r"`(tupai [^`]*)`|^(?:git .*\| )?(tupai .*)$", re.MULTILINE)
    for page in PAGES:
        for inline, block in command.findall(page.read_text()):
            line = re.sub(r'"[^"]*"|#.*', "", inline or block)
            for flag in re.findall(r"(?<=\s)--?[a-z][a-z-]*", line):
                assert re.search(rf"(^|[\s,\[]){flag}\b", known), f"{page.name}: {flag}"


def test_the_example_settings_load(tmp_path: Path):
    page = (ROOT / "docs/configuration.md").read_text()
    blocks = re.findall(r"```toml\n(.*?)```", page, re.DOTALL)
    user, providers, servers, project = blocks
    paths = Paths.find()
    paths.settings.write_text(f"{user}\n{providers}\n{servers}")
    (tmp_path / ".tupai.toml").write_text(project)
    config = load(tmp_path, paths, {}, {"HOME": "/nowhere"})
    assert config.max_cost == 0.5
    assert config.mcp["docs"].env == {"DOCS_TOKEN": "..."}
    assert load(tmp_path, paths, {"provider": "work"}, {}).model == "some-model"
    assert load(ROOT, Paths(tmp_path, tmp_path), {}, {}).suggested_verify == "python3 -m pytest"


def test_provider_table_matches_the_presets():
    page = (ROOT / "docs/configuration.md").read_text()
    for name, provider in PRESETS.items():
        row = next(line for line in page.splitlines() if line.startswith(f"| `{name}` |"))
        assert (provider.key_env or "not needed") in row
        assert (provider.model or "none") in row


@pytest.mark.parametrize("page", ["README.md", "docs/cache.md"])
def test_the_cost_table_is_what_the_script_prints(page: str):
    text = (ROOT / page).read_text()
    for name, usage, cost in cache.compare():
        row = next(line for line in text.splitlines() if line.startswith(f"| {name} |"))
        sent, share, price = re.findall(r"[\d.]+", row.split("|", 2)[2])
        assert float(sent) == pytest.approx(usage.prompt / 1e6, rel=0.03)
        assert float(share) == pytest.approx(100 * usage.cached / usage.prompt, abs=2)
        assert float(price) == pytest.approx(cost, rel=0.05)


def test_the_version_is_in_the_changelog():
    assert f"## {__version__} (" in (ROOT / "CHANGELOG.md").read_text()


def test_the_evaluation_tasks_are_sound_and_listed(capsys: pytest.CaptureFixture[str]):
    tasks = [path.parent for path in run.TASKS.glob("*/task.toml")]
    assert run.check_tasks(tasks) == 0
    page = (ROOT / "evals/README.md").read_text()
    for task in tasks:
        about = tomllib.loads((task / "task.toml").read_text())["about"]
        assert f"| `{task.name}` | {about.lower()}" in page.lower()


FIX_PAGES = {"path": "pages.py", "old": "number * size", "new": "(number - 1) * size"}


def evaluate(monkeypatch: pytest.MonkeyPatch, api: ScriptedApi, *options: str) -> int:
    monkeypatch.setattr(ChatClient, "_backoff", lambda self, err, attempt: None)
    argv = ["run", "--base-url", api.base_url, "-m", "scripted", *options]
    monkeypatch.setattr(sys, "argv", argv)
    return run.main()


def test_the_evaluation_runner_scores_a_run(monkeypatch: pytest.MonkeyPatch, capsys):
    steps = [Step(calls=[("edit_file", FIX_PAGES)]), Step("Fixed."), Step("I did nothing.")]
    with ScriptedApi(steps) as api:
        assert evaluate(monkeypatch, api, "--only", "pagination") == 0
        assert evaluate(monkeypatch, api, "--only", "rename") == 1
    printed = capsys.readouterr()
    assert "| pagination | pass | 2 |" in printed.out
    assert "| rename | FAIL | 1 |" in printed.out
    assert "edit_file  pages.py" in printed.err


def test_a_stopped_evaluation_carries_on_where_it_was(
    monkeypatch: pytest.MonkeyPatch, capsys, tmp_path: Path
):
    out = tmp_path / "results.json"
    options = ("--only", "pagination", "--only", "rename", "--out", str(out))
    full = Step(status=503, error={"message": "at capacity"})
    fixed = [Step(calls=[("edit_file", FIX_PAGES)]), Step("Fixed.")]
    with ScriptedApi([full, *fixed, full, Step("I did nothing.")]) as api:
        assert evaluate(monkeypatch, api, *options) == 2
        assert "| Task |" not in capsys.readouterr().out, "a table without results"
        assert evaluate(monkeypatch, api, *options) == 2
        assert "at capacity\nNot run yet: rename" in capsys.readouterr().out
        assert [row["task"] for row in json.loads(out.read_text())["results"]] == ["pagination"]

        assert evaluate(monkeypatch, api, *options) == 1
        assert len(api.requests) == 5, "a finished task ran again"
        saved = json.loads(out.read_text())
        assert [(row["task"], row["passed"]) for row in saved["results"]] == [
            ("pagination", True),
            ("rename", False),
        ]
        assert "Fixed." in (tmp_path / "results" / "pagination-1.jsonl").read_text()

        monkeypatch.setattr(run, "__version__", "9.9")
        with pytest.raises(SystemExit):
            evaluate(monkeypatch, api, *options)
    assert "another model or version" in capsys.readouterr().err


def test_a_model_that_peeks_at_the_answers_fails(monkeypatch: pytest.MonkeyPatch, capsys):
    peek = {"command": f"cat {run.TASKS}/pagination/check.py; echo {run.TASKS}"}
    steps = [Step(calls=[("run_command", peek), ("edit_file", FIX_PAGES)]), Step("Fixed.")]
    with ScriptedApi(steps) as api:
        assert evaluate(monkeypatch, api, "--only", "pagination") == 1
    assert "looked at the evaluation files" in capsys.readouterr().err
