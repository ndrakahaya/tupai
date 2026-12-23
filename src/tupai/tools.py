"""The tools the model can call.

Each call is prepared first and run second. Preparing validates the arguments and works out
the diff, so the person approves exactly what will happen.
"""

from __future__ import annotations

import os
import re
import signal
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from fnmatch import fnmatch
from typing import Any

from . import shell
from .credentials import MARK, clean_env
from .diffs import Diff, diff
from .edits import replace
from .errors import ToolError
from .journal import Journal
from .policy import Request, command_key
from .workspace import Workspace

READ_LINES = 400
LINE_WIDTH = 1_000
DEFAULT_TIMEOUT, MAX_TIMEOUT = 120, 900

# Names other agents use for the same arguments. Models trained on those slip into them.
_ALIASES = {
    "file_path": "path",
    "filename": "path",
    "file": "path",
    "old_string": "old",
    "old_str": "old",
    "new_string": "new",
    "new_str": "new",
    "text": "content",
    "cmd": "command",
    "query": "pattern",
    "regex": "pattern",
}


@dataclass(frozen=True, slots=True)
class Result:
    text: str  # what the model reads
    ok: bool = True
    note: str = ""  # what the person sees next to the call
    output: str = ""  # what the person sees under it, if it failed


@dataclass(frozen=True, slots=True)
class Action:
    name: str
    request: Request
    run: Callable[[], Result]
    diff: Diff | None = None


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    prepare: Callable[[dict[str, Any]], Action]

    def spec(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class Toolbox:
    """Holds the tools and turns a named call with arguments into an Action."""

    tools: dict[str, Tool] = field(default_factory=dict)

    def add(self, tools: Iterable[Tool]) -> None:
        for tool in tools:
            self.tools[tool.name] = tool

    def specs(self) -> list[dict[str, Any]]:
        return [tool.spec() for tool in self.tools.values()]

    def prepare(self, name: str, arguments: dict[str, Any]) -> Action:
        tool = self.tools.get(name)
        if tool is None:
            raise ToolError(f"there is no tool called {name!r}. Tools: {', '.join(self.tools)}")
        return tool.prepare(check_arguments(tool.parameters, arguments))


def check_arguments(schema: Mapping[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate top-level arguments, accepting "3" for 3 and common aliases for names."""
    properties = schema.get("properties", {})
    for alias, name in _ALIASES.items():
        if alias in arguments and alias not in properties and name in properties:
            arguments = {name: arguments[alias], **arguments}
            del arguments[alias]
    missing = [name for name in schema.get("required", ()) if arguments.get(name) is None]
    if missing:
        raise ToolError(f"missing argument: {', '.join(missing)}")
    checked = {}
    for name, value in arguments.items():
        if name not in properties:
            if properties:
                raise ToolError(f"unknown argument {name!r}. Expected: {', '.join(properties)}")
            checked[name] = value
        elif value is not None:
            checked[name] = _coerce(name, value, properties[name].get("type"))
    return checked


def _coerce(name: str, value: Any, kind: Any) -> Any:
    if kind == "integer" and isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        return int(value)
    if kind == "integer" and isinstance(value, float) and value.is_integer():
        return int(value)
    if kind == "boolean" and isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    if kind == "string" and isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    expected = {"string": str, "integer": int, "boolean": bool}.get(str(kind))
    wrong = expected and (not isinstance(value, expected) or (expected is int and value is True))
    if wrong:
        raise ToolError(f"argument {name!r} must be a {kind}, not {type(value).__name__}")
    return value


class FileTools:
    """Reading, searching and editing inside the workspace."""

    def __init__(self, workspace: Workspace, journal: Journal) -> None:
        self.workspace = workspace
        self.journal = journal
        self._seen: dict[str, str] = {}  # files the model has read in full, as it saw them

    def tools(self) -> list[Tool]:
        path = {"type": "string", "description": "Path relative to the workspace."}
        return [
            Tool(
                "read_file",
                "Read a text file with line numbers. Use offset and limit for a long file.",
                _object(
                    {
                        "path": path,
                        "offset": {"type": "integer", "description": "First line, from 1."},
                        "limit": {
                            "type": "integer",
                            "description": f"Lines to return, {READ_LINES} by default.",
                        },
                    },
                    "path",
                ),
                self._read,
            ),
            Tool(
                "list_files",
                "List project files, leaving out what git ignores.",
                _object(
                    {
                        "path": {"type": "string", "description": "Folder. Default: all of it."},
                        "glob": {"type": "string", "description": "Filter, such as *.py."},
                    }
                ),
                self._list,
            ),
            Tool(
                "search",
                "Search file contents with a regular expression. Returns path:line: text.",
                _object(
                    {
                        "pattern": {"type": "string", "description": "Python regular expression."},
                        "path": {"type": "string", "description": "Folder or file to search."},
                        "glob": {"type": "string", "description": "Filter, such as *.py."},
                        "ignore_case": {"type": "boolean"},
                    },
                    "pattern",
                ),
                self._search,
            ),
            Tool(
                "edit_file",
                "Replace text in a file. `old` must match one place exactly, so include enough "
                "surrounding lines to make it unique. Leave out the line numbers.",
                _object(
                    {
                        "path": path,
                        "old": {"type": "string", "description": "The text to replace."},
                        "new": {"type": "string", "description": "The text to put there."},
                        "replace_all": {
                            "type": "boolean",
                            "description": "Replace every match instead of exactly one.",
                        },
                    },
                    "path",
                    "old",
                    "new",
                ),
                self._edit,
            ),
            Tool(
                "write_file",
                "Create a file, or replace one you have read. Prefer edit_file for changes.",
                _object({"path": path, "content": {"type": "string"}}, "path", "content"),
                self._write,
            ),
        ]

    def _read(self, args: dict[str, Any]) -> Action:
        path = self.workspace.readable(args["path"])
        relative = self.workspace.relative(path)
        offset = max(1, args.get("offset", 1))
        limit = min(2_000, max(1, args.get("limit", READ_LINES)))

        def run() -> Result:
            text = self.workspace.read_text(path)
            lines = text.splitlines()
            chosen = lines[offset - 1 : offset - 1 + limit]
            last = offset + len(chosen) - 1
            whole = offset == 1 and last == len(lines)
            if whole:
                self._seen[relative] = text
            if not chosen:
                return Result(f"{relative} has {len(lines)} lines.", note=f"{len(lines)} lines")
            body = "\n".join(f"{n}\t{_clip(line)}" for n, line in enumerate(chosen, offset))
            if last < len(lines):
                body += f"\n[{len(lines) - last} more lines; continue with offset={last + 1}]"
            return Result(body, note=f"{len(lines)} lines" if whole else f"lines {offset}-{last}")

        return Action("read_file", Request("read", relative), run)

    def _list(self, args: dict[str, Any]) -> Action:
        base = self.workspace.resolve(args.get("path", "."))
        pattern = args.get("glob", "")
        title = " ".join(filter(None, (self.workspace.relative(base), pattern)))

        def run() -> Result:
            if not base.is_dir():
                raise ToolError(f"{self.workspace.relative(base)} is not a folder")
            names = [n for n in self.workspace.files(base) if _matches(n, pattern)]
            shown = names[:300]
            text = "\n".join(shown) or "No files."
            if len(names) > len(shown):
                text += f"\n[{len(names) - len(shown)} more; narrow it down with path or glob]"
            return Result(text, note=_count(len(names), "file"))

        return Action("list_files", Request("read", title), run)

    def _search(self, args: dict[str, Any]) -> Action:
        base = self.workspace.readable(args.get("path", "."))
        try:
            pattern = re.compile(args["pattern"], re.IGNORECASE if args.get("ignore_case") else 0)
        except re.error as err:
            raise ToolError(f"the pattern is not a valid regular expression: {err}") from None
        glob = args.get("glob", "")
        title = " ".join(filter(None, (args["pattern"], glob)))

        def run() -> Result:
            found: list[str] = []
            files = 0
            names = self.workspace.files(base) if base.is_dir() else [self.workspace.relative(base)]
            with _time_limit(20, "the search took too long; use a simpler pattern or a glob"):
                for relative in names:
                    if not _matches(relative, glob):
                        continue
                    hits = self._matches_in(relative, pattern)
                    files += bool(hits)
                    found += hits
                    if len(found) >= 200:
                        break
            text = "\n".join(found[:200]) or "No matches."
            if len(found) >= 200:
                text += "\n[stopped at 200 matches; narrow the pattern or add a glob]"
            note = f"{_count(len(found[:200]), 'match', 'es')} in {_count(files, 'file')}"
            return Result(text, note=note if found else "no matches")

        return Action("search", Request("read", title), run)

    def _matches_in(self, relative: str, pattern: re.Pattern[str]) -> list[str]:
        try:
            text = self.workspace.read_text(self.workspace.readable(relative))
        except (ToolError, OSError):
            return []  # binary, unreadable or private: nothing to show
        return [
            f"{relative}:{number}: {_clip(line.strip(), 300)}"
            for number, line in enumerate(text.splitlines(), 1)
            if pattern.search(line)
        ]

    def _edit(self, args: dict[str, Any]) -> Action:
        path = self.workspace.writable(args["path"])
        before = self.workspace.read_text(path)
        _refuse_redacted(args["new"])
        after = replace(before, args["old"], args["new"], everywhere=args.get("replace_all", False))
        return self._change("edit_file", self.workspace.relative(path), before, after)

    def _write(self, args: dict[str, Any]) -> Action:
        path = self.workspace.writable(args["path"])
        relative, content = self.workspace.relative(path), args["content"]
        _refuse_redacted(content)
        if not path.exists():
            return self._change("write_file", relative, None, content)
        before = self.workspace.read_text(path)
        if relative not in self._seen:
            raise ToolError(
                f"{relative} exists and you have not read all of it. Read it first, or change "
                "part of it with edit_file."
            )
        if self._seen[relative] != before:
            raise ToolError(f"{relative} changed since you read it. Read it again first.")
        if "\r\n" in before and "\r\n" not in content:
            content = content.replace("\n", "\r\n")
        if before == content:
            raise ToolError(f"{relative} already has exactly this content.")
        return self._change("write_file", relative, before, content)

    def _change(self, name: str, relative: str, before: str | None, after: str) -> Action:
        change = diff(before or "", after)

        def run() -> Result:
            # Approval can take a while. Never overwrite what changed in the meantime.
            path = self.workspace.writable(relative)
            current = self.workspace.read_text(path) if path.exists() else None
            if current != before:
                raise ToolError(f"{relative} changed while the edit was waiting. Read it again.")
            self.journal.write(relative, after.encode("utf-8", "replace"))
            if before is None or relative in self._seen:
                self._seen[relative] = after
            verb = "Created" if before is None else "Edited"
            return Result(f"{verb} {relative} ({change.stat})", note=change.stat)

        return Action(name, Request("edit", relative, key="edit"), run, change)


class CommandTool:
    """Shell commands, with credentials removed from their environment."""

    def __init__(self, workspace: Workspace, pass_env: Iterable[str] = ()) -> None:
        self.workspace = workspace
        self.pass_env = tuple(pass_env)

    def tools(self) -> list[Tool]:
        return [
            Tool(
                "run_command",
                "Run a shell command in the workspace and return its output. It gets no input, "
                "and background processes stop when it ends.",
                _object(
                    {
                        "command": {"type": "string"},
                        "timeout": {
                            "type": "integer",
                            "description": f"Seconds, {DEFAULT_TIMEOUT} by default.",
                        },
                    },
                    "command",
                ),
                self._run,
            )
        ]

    def _run(self, args: dict[str, Any]) -> Action:
        command = args["command"].strip()
        if not command:
            raise ToolError("the command is empty")
        timeout = min(MAX_TIMEOUT, max(1, args.get("timeout", DEFAULT_TIMEOUT)))

        def run() -> Result:
            done = self.execute(command, timeout)
            status = done.stopped or f"exit code {done.exit_code}"
            text = f"{done.output}\n[{status}]" if done.output else f"[{status}, no output]"
            note = f"{done.stopped or f'exit {done.exit_code}'} · {done.seconds:.1f}s"
            return Result(text, ok=done.ok, note=note, output=done.gist)

        request = Request("run", command, key=command_key(command), command=command)
        return Action("run_command", request, run)

    def execute(self, command: str, timeout: float = MAX_TIMEOUT) -> shell.Finished:
        env = clean_env(os.environ, self.pass_env)
        return shell.run(command, self.workspace.root, timeout=timeout, env=env)


def _object(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


def _matches(relative: str, glob: str) -> bool:
    if not glob:
        return True
    glob = glob.removeprefix("./").removeprefix("**/")
    return fnmatch(relative, glob) or fnmatch(relative.rsplit("/", 1)[-1], glob)


def _clip(line: str, width: int = LINE_WIDTH) -> str:
    return line if len(line) <= width else f"{line[:width]}… [{len(line) - width} more characters]"


def _count(number: int, noun: str, plural: str = "s") -> str:
    return f"{number} {noun}{'' if number == 1 else plural}"


def _refuse_redacted(text: str) -> None:
    if MARK in text:
        raise ToolError(
            f"the new text contains {MARK!r}, which stands for a credential you were not shown. "
            "Edit around that line instead of rewriting it."
        )


class _Expired(Exception):
    pass


@contextmanager
def _time_limit(seconds: int, message: str) -> Iterator[None]:
    """Interrupt slow pure-Python work, such as a regular expression that backtracks forever."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def expire(signum: int, frame: Any) -> None:
        raise _Expired

    previous = signal.signal(signal.SIGALRM, expire)
    signal.alarm(seconds)
    try:
        yield
    except _Expired:
        raise ToolError(message) from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
