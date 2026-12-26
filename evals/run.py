"""Run the evaluation tasks against a model, or check the tasks themselves.

    python -m evals.run --check                      # no model: are the tasks sound?
    python -m evals.run -m deepseek-v4.1-flash-1214  # needs an API key

The agent runs in auto mode, so commands the model picks run on this machine without asking.
`evals/docker.sh MODEL` runs the same thing in a container.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

from tupai import __version__
from tupai.api import ApiError
from tupai.app import App
from tupai.config import Paths, load
from tupai.errors import ConfigError
from tupai.events import Event
from tupai.journal import write_atomic
from tupai.ui import visible

TASKS = Path(__file__).parent / "tasks"
RETRIES = 20  # about seven minutes, because a busy provider says nothing about the model


@contextmanager
def workspace(task: Path) -> Iterator[Path]:
    """A fresh copy of a task's starting files."""
    with tempfile.TemporaryDirectory(prefix=f"tupai-{task.name}-") as folder:
        root = Path(folder).resolve() / "project"
        copy(task / "start", root)
        yield root


def copy(source: Path, target: Path) -> None:
    """Copy a tree over another. `dot-env` becomes `.env`, which would look odd in this repo."""
    for path in sorted(source.rglob("*")):
        if path.is_file():
            relative = path.relative_to(source)
            name = relative.name.replace("dot-", ".", 1) if relative.name.startswith("dot-") else ""
            destination = target / (relative.with_name(name) if name else relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)


def check(task: Path, root: Path, transcript: Path) -> str:
    """Run a task's check in a workspace. Returns why it failed, or an empty string."""
    done = subprocess.run(
        [sys.executable, str(task / "check.py")],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(root), "TRANSCRIPT": str(transcript)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    lines = done.stderr.strip().splitlines()
    return (lines[-1] if lines else "failed") if done.returncode else ""


def check_tasks(tasks: list[Path]) -> int:
    """Each check must fail on the starting files and pass on the reference solution."""
    broken = 0
    with tempfile.NamedTemporaryFile() as empty:
        for task in tasks:
            with workspace(task) as root:
                fails_first = bool(check(task, root, Path(empty.name)))
            with workspace(task) as root:
                copy(task / "solution", root)
                problem = check(task, root, Path(empty.name))
            sound = fails_first and not problem
            broken += not sound
            why = problem or ("" if fails_first else "passes before any work is done")
            print(f"{'ok  ' if sound else 'BAD '} {task.name}{f': {why}' if why else ''}")
    return 1 if broken else 0


def progress(event: Event) -> None:
    """A line for every call and every wait, so that a slow model does not look stuck."""
    data = event.data
    if event.kind in ("result", "verified"):
        name = data.get("name", "verify")
        title = visible(data["title"]).split("\n")[0][:60]
        note = visible(data["note"]).split("\n")[0][:80]
        print(f"    {name}  {title}  ({note})", file=sys.stderr, flush=True)
    elif event.kind == "retry":
        text = visible(data["text"])
        print(f"    waiting {data['wait']:.0f}s: {text}", file=sys.stderr, flush=True)


def attempt(task: Path, options: argparse.Namespace, transcript: Path | None) -> dict[str, Any]:
    """Let the agent work on a task and check what it did.

    Raises ApiError if the provider could not serve it, which is not a result.
    """
    about = tomllib.loads((task / "task.toml").read_text("utf-8"))
    row: dict[str, Any] = {"task": task.name}
    with workspace(task) as root, tempfile.TemporaryDirectory() as state:
        flags = {
            "provider": options.provider,
            "base_url": options.base_url,
            "model": options.model,
            "effort": options.effort,
            "mode": "auto",
            "max_steps": 40,
            "verify": about.get("verify"),
        }
        paths = Paths.find()
        config = load(root, paths, flags, os.environ)
        app = App(config, root, Paths(paths.config, Path(state)), progress)
        app.client.retries = RETRIES
        log = app.session.folder / "messages.jsonl"
        try:
            turn = app.run(about["prompt"])
        except ApiError as err:
            if err.retryable or err.status in (401, 402, 403, 404, 429):
                raise
            return {**row, "passed": False, "why": f"the provider refused the request: {err}"}
        finally:
            app.close()
            if transcript and log.exists():
                transcript.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(log, transcript)
        outcome = turn.to_dict()
        why = check(task, root, log)
        if str(TASKS) in log.read_text("utf-8"):
            why = "it looked at the evaluation files"
    kept = {key: outcome[key] for key in ("status", "steps", "tokens", "cost_usd", "seconds")}
    return {**row, "passed": not why, "why": why, **kept}


def finished(out: Path | None, about: dict[str, Any]) -> list[dict[str, Any]]:
    """Results that an earlier, interrupted run already saved."""
    if out is None or not out.exists():
        return []
    saved = json.loads(out.read_text("utf-8"))
    if {key: saved.get(key) for key in about} != about:
        raise ConfigError(f"{out} has results from another model or version. Pick another file.")
    rows: list[dict[str, Any]] = saved["results"]
    return rows


def table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| Task | Result | Steps | Tokens in | Cached | Tokens out | Cost | Time |",
        "|---|---|--:|--:|--:|--:|--:|--:|",
    ]
    for row in rows:
        tokens = row.get("tokens") or {"input": 0, "cached": 0, "output": 0}
        share = f"{100 * tokens['cached'] / tokens['input']:.0f}%" if tokens["input"] else "-"
        cost = row.get("cost_usd")
        lines.append(
            f"| {row['task']} | {'pass' if row['passed'] else 'FAIL'} | {row.get('steps', 0)} "
            f"| {tokens['input']:,} | {share} | {tokens['output']:,} "
            f"| {'-' if cost is None else f'${cost:.4f}'} | {row.get('seconds', 0):.0f}s |"
        )
    passed = sum(row["passed"] for row in rows)
    return "\n".join([*lines, "", f"{passed} of {len(rows)} passed. Costs are at list price."])


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.run",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--check", action="store_true", help="check the tasks, without a model")
    parser.add_argument("--only", metavar="TASK", action="append", help="run just this task")
    parser.add_argument("--repeat", type=int, default=1, metavar="N", help="tries per task")
    parser.add_argument("--provider")
    parser.add_argument("--base-url")
    parser.add_argument("-m", "--model")
    parser.add_argument("--effort")
    parser.add_argument("--out", type=Path, metavar="FILE",
                        help="save the results, and carry on from there if it exists")  # fmt: skip
    options = parser.parse_args()

    tasks = [path for path in sorted(TASKS.iterdir()) if (path / "task.toml").is_file()]
    if options.only:
        tasks = [task for task in tasks if task.name in options.only]
    if not tasks:
        parser.error(f"no such task; there are {', '.join(p.name for p in TASKS.iterdir())}")
    if options.check:
        return check_tasks(tasks)

    about = {"tupai": __version__, "model": options.model, "effort": options.effort}
    try:
        rows = finished(options.out, about)
    except ConfigError as err:
        parser.error(str(err))

    waiting = []
    for task in tasks:
        done = sum(row["task"] == task.name for row in rows)
        waiting += [(task, number) for number in range(done, options.repeat)]
    problem = ""
    for index, (task, number) in enumerate(waiting):
        print(f"{task.name}", file=sys.stderr, flush=True)
        folder = options.out.with_suffix("") if options.out else None
        transcript = folder / f"{task.name}-{number + 1}.jsonl" if folder else None
        try:
            rows.append(attempt(task, options, transcript))
        except ConfigError as err:
            parser.error(str(err))
        except ApiError as err:
            left = ", ".join(dict.fromkeys(task.name for task, _ in waiting[index:]))
            problem = f"Stopped, because the provider says: {err}\nNot run yet: {left}"
            break
        why = f": {rows[-1]['why']}" if rows[-1]["why"] else ""
        print(f"  {'pass' if rows[-1]['passed'] else 'FAIL'}{why}", file=sys.stderr, flush=True)
        if options.out:
            saved = {**about, "date": date.today().isoformat(), "results": rows}
            write_atomic(options.out, (json.dumps(saved, indent=2) + "\n").encode())
    if rows:
        print(f"\n{table(rows)}")
    if problem:
        print(f"\n{problem}")
        if options.out:
            print("Run the same command again later to finish.")
        return 2
    return 0 if all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
