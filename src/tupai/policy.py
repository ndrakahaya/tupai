"""Deciding which actions run, which ask first, and which are refused.

The approval prompt is the boundary. The lists here only decide when to show it: `safe` skips
it for commands that can do nothing but look, and `danger` keeps it even in auto mode. A
determined command can dodge a pattern, so auto mode belongs in a container or a throwaway
checkout.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

from .credentials import is_secret_file

MODES = ("plan", "ask", "edit", "auto")
Kind = Literal["read", "edit", "run", "mcp"]

_OPERATORS = {";", "&&", "||", "|", "&", "|&", ";;", "\n"}
_WRAPPERS = {"env", "time", "nohup", "nice", "command", "exec", "builtin", "xargs", "stdbuf"}
_SHELLS = {"sh", "bash", "zsh", "dash", "fish", "ksh"}
_INTERPRETERS = {"python", "python3", "node", "perl", "ruby"}
_GROUPED = {
    "git", "npm", "pnpm", "yarn", "bun", "cargo", "go", "uv", "pip", "poetry", "docker", "make",
    "just", "gh", "python", "python3", "node", "npx", "uvx", "dotnet", "mvn", "gradle",
}  # fmt: skip
_SAFE_GIT = {
    "status": {"-s", "-b", "-sb", "--short", "--branch", "--porcelain"},
    "diff": {"--stat", "--cached", "--staged", "--name-only", "--name-status", "--no-color"},
    "log": {"--oneline", "--stat", "--graph", "--decorate", "--all", "-n", "-p"},
    "show": {"--stat", "--name-only", "--no-color"},
    "branch": {"-a", "-v", "-vv", "--show-current", "--list"},
}
_RISKY_GIT = {
    "push": "publishes commits",
    "clean": "deletes untracked files",
    "reset": "can discard changes",
    "restore": "discards changes",
    "checkout": "can discard changes",
    "rebase": "rewrites history",
    "filter-branch": "rewrites history",
}
_RISKY = {
    "sudo": "runs as root",
    "su": "runs as another user",
    "doas": "runs as root",
    "dd": "writes raw devices",
    "mkfs": "formats a disk",
    "shutdown": "powers off the machine",
    "reboot": "restarts the machine",
    "crontab": "schedules commands",
    "ssh": "reaches another machine",
    "scp": "copies to another machine",
    "sftp": "copies to another machine",
    "rsync": "can copy to another machine",
    "nc": "opens a raw connection",
    "ncat": "opens a raw connection",
    "socat": "opens a raw connection",
    "terraform": "changes infrastructure",
    "kubectl": "changes a cluster",
}
_PUBLISH = {("npm", "publish"), ("cargo", "publish"), ("uv", "publish"), ("twine", "upload"),
            ("poetry", "publish"), ("gh", "release"), ("gh", "pr"), ("docker", "push")}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Request:
    """What the gate needs to know about an action."""

    kind: Kind
    title: str
    key: str = ""  # what "always" remembers
    command: str = ""


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    note: str = ""
    always: bool = False


Ask = Callable[[Request, str], Decision]


class Gate:
    def __init__(
        self, mode: str = "ask", ask: Ask | None = None, allow: Iterable[str] = ()
    ) -> None:
        self.mode = mode
        self.ask = ask
        self.allow = {tuple(rule.split()) for rule in allow if rule.split()}
        self._always: set[str] = set()

    def check(self, request: Request) -> Decision:
        if request.kind == "read" or (request.command and self._is_routine(request.command)):
            return Decision(True)
        if self.mode == "plan":
            return Decision(False, "Plan mode is read-only. Describe the change, do not make it.")
        risk = danger(request.command) if request.command else ""
        if not risk:
            if self.mode == "auto" or (self.mode == "edit" and request.kind == "edit"):
                return Decision(True)
            if request.key and request.key in self._always:
                return Decision(True)
        if self.ask is None:
            return Decision(
                False,
                f"This needs approval{f' because it {risk}' if risk else ''}, and nobody is here "
                "to give it. Find another way, or finish and say what is left to do.",
            )
        decision = self.ask(request, risk)
        if decision.allowed and decision.always and request.key and not risk:
            self._always.add(request.key)
        return decision

    def _is_routine(self, command: str) -> bool:
        if is_safe(command):
            return True
        words = simple_words(command)
        return bool(words) and any(tuple(words[: len(rule)]) == rule for rule in self.allow)


def simple_words(command: str) -> list[str]:
    """The words of one plain command, or [] if the shell would do anything more with it."""
    if re.search(r"[;&|<>$`(){}\n\\*?\[\]~#!]", command):
        return []
    try:
        return shlex.split(command)
    except ValueError:
        return []


def is_safe(command: str) -> bool:
    """Whether a command can only look around inside the workspace."""
    words = simple_words(command)
    if not words:
        return False
    if words == ["pwd"]:
        return True
    if words[0] == "ls":
        flags, paths = _split_flags(words[1:])
        return all(re.fullmatch(r"-[1aAlhrRtSF]+", flag) for flag in flags) and _inside(paths)
    if words[0] == "git" and len(words) > 1 and words[1] in _SAFE_GIT:
        flags, paths = _split_flags(words[2:])
        known = _SAFE_GIT[words[1]]
        if words[1] == "branch" and paths:
            return False  # `git branch name` creates one
        return all(f in known or re.fullmatch(r"-\d+", f) for f in flags) and _inside(paths)
    return False


def danger(command: str) -> str:
    """Why a command should be approved even in auto mode, or an empty string."""
    if ":(){" in command.replace(" ", ""):
        return "is a fork bomb"
    if re.search(r"\b(ba|z|da|k|fi)?sh\s+<\(", command):
        return "runs whatever is piped into it"
    if re.search(r">\s*[\"']?(~|\.\./|/(?!dev/(null|stdout|stderr|tty)\b|tmp/))", command):
        return "writes outside the workspace"
    try:
        # Backticks and newlines both start another command, so read them as separators.
        flat = re.sub(r"[`\n]", " ; ", command)
        lexer = shlex.shlex(flat, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return "could not be parsed"
    segments: list[list[str]] = [[]]
    joints: list[str] = []
    for token in tokens:
        if token in _OPERATORS or set(token) <= set(";&|()"):
            segments.append([])
            joints.append(token)
        else:
            segments[-1].append(token)
    for index, words in enumerate(segments):
        piped = index > 0 and "|" in joints[index - 1]
        if reason := _segment_danger(words, piped=piped):
            return reason
    return ""


def _segment_danger(words: list[str], *, piped: bool) -> str:
    words = _unwrap(words)
    if not words:
        return ""
    name, rest = words[0].rsplit("/", 1)[-1], words[1:]
    if name in _RISKY or name.startswith("mkfs"):
        return _RISKY.get(name, _RISKY["mkfs"])
    if any(is_secret_file(word.rsplit("=", 1)[-1].lstrip("@")) for word in rest):
        return "touches a file that usually holds credentials"
    if name in _SHELLS:
        script = next((i for i, w in enumerate(rest) if re.fullmatch(r"-\w*c", w)), None)
        if script is not None and script + 1 < len(rest):
            return danger(rest[script + 1])
    if name in _SHELLS | _INTERPRETERS and piped and all(w.startswith("-") for w in rest):
        return "runs whatever is piped into it"
    if name == "eval":
        return "runs text as a command"
    if name == "rm" and _rm_is_wide(rest):
        return "deletes a whole folder"
    if name == "curl" and any(re.match(r"-[dFT]|--(data|form|upload)|POST|PUT", w) for w in rest):
        return "sends data to another machine"
    if name == "find" and {"-delete", "-exec", "-execdir"} & set(rest):
        return "changes every file it finds"
    if name in ("chmod", "chown") and any(re.fullmatch(r"-\w*R\w*|--recursive", w) for w in rest):
        return "changes permissions recursively"
    if name == "git":
        subcommand = next(iter(_skip_git_options(rest)), "")
        return _RISKY_GIT.get(subcommand, "")
    if rest and (name, rest[0]) in _PUBLISH:
        return "publishes outside this machine"
    return ""


def _rm_is_wide(rest: list[str]) -> bool:
    flags, paths = _split_flags(rest)
    recursive = any(flag == "--recursive" or re.fullmatch(r"-\w*[rR]\w*", flag) for flag in flags)
    return recursive or any(path.startswith(("/", "~", "$")) or "*" in path for path in paths)


def _unwrap(words: list[str]) -> list[str]:
    """Drop variable assignments and wrappers such as env or time from the front."""
    index = 0
    while index < len(words):
        word = words[index]
        if re.match(r"\w+=", word) or word in _WRAPPERS or (index and word.startswith("-")):
            index += 1
        else:
            break
    return words[index:]


def _skip_git_options(rest: list[str]) -> list[str]:
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        index += 2 if rest[index] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    return rest[index:]


def command_key(command: str) -> str:
    """What approving "always" covers: the program and its subcommand, or this exact line."""
    words = simple_words(command)
    if not words or words[0] in _WRAPPERS | _SHELLS:
        return command
    grouped = words[0] in _GROUPED and len(words) > 1
    if grouped and words[0] in ("python", "python3") and words[1] == "-m" and len(words) > 2:
        return " ".join(words[:3])
    if grouped and words[1].startswith("-"):
        return command
    return " ".join(words[: 2 if grouped else 1])


def _split_flags(words: list[str]) -> tuple[list[str], list[str]]:
    flags = [word for word in words if word.startswith("-") and word != "--"]
    return flags, [word for word in words if not word.startswith("-")]


def _inside(paths: list[str]) -> bool:
    return not any(
        path.startswith("/") or ".." in path or is_secret_file(path.rsplit(":", 1)[-1])
        for path in paths
    )
