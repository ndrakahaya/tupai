"""The project directory: the only place tools can read or write."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterable, Mapping
from fnmatch import fnmatch
from pathlib import Path

from .credentials import HOME_FILES, is_secret_file, secret_values, secret_variables
from .errors import ToolError

_SKIP = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", "dist", "build", "target", ".next", ".idea", ".gradle",
}  # fmt: skip
MAX_FILE = 5 * 1024 * 1024
MAX_WALK = 50_000  # files looked at outside git, in case someone starts tupai in a home folder


class Workspace:
    def __init__(self, root: Path | str, protect: Iterable[str] = ()) -> None:
        self.root = Path(root).resolve()
        self.protect = tuple(protect)

    def resolve(self, path: str) -> Path:
        """The real path for a model-supplied one, or ToolError if it leaves the workspace."""
        if "\0" in path:
            raise ToolError("the path contains a null byte")
        full = (self.root / os.path.expanduser(path or ".")).resolve()
        if full != self.root and self.root not in full.parents:
            raise ToolError(f"{path} is outside the workspace ({self.root})")
        return full

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def readable(self, path: str) -> Path:
        full = self.resolve(path)
        relative = self.relative(full)
        if is_secret_file(relative):
            raise ToolError(f"{relative} usually holds credentials, so it stays out of the chat")
        self._check_protected(relative)
        return full

    def writable(self, path: str) -> Path:
        full = self.readable(path)
        relative = self.relative(full)
        if full == self.root or full.is_dir():
            raise ToolError(f"{relative} is a directory")
        if ".git" in Path(relative).parts:
            raise ToolError("files inside .git can run code, so they are off limits")
        return full

    def _check_protected(self, relative: str) -> None:
        for pattern in self.protect:
            if fnmatch(relative, pattern) or relative.startswith(pattern.rstrip("/") + "/"):
                raise ToolError(f"{relative} is protected by this project's settings")

    def read_text(self, path: Path) -> str:
        """The file as text. Refuses what cannot be written back unchanged."""
        relative = self.relative(path)
        if not path.exists():
            raise ToolError(f"{relative} does not exist{self._similar(path)}")
        if path.is_dir():
            raise ToolError(f"{relative} is a directory; use list_files")
        if not path.is_file():
            raise ToolError(f"{relative} is not a regular file")
        if path.stat().st_size > MAX_FILE:
            raise ToolError(f"{relative} is larger than {MAX_FILE // 1024 // 1024} MB")
        data = path.read_bytes()
        if b"\0" in data[:8192]:
            raise ToolError(f"{relative} is a binary file")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise ToolError(f"{relative} is not UTF-8 text") from None

    def files(self, base: Path | None = None) -> list[str]:
        """Workspace-relative files under base, without what git ignores."""
        base = base or self.root
        # Git finds nothing when a parent repository ignores this whole folder. Walk it then.
        names = self._git_files(base) or self._walk(base)
        return sorted(name for name in names if not self._hidden(name))

    def _hidden(self, relative: str) -> bool:
        try:
            self._check_protected(relative)
        except ToolError:
            return True
        return False

    def _git_files(self, base: Path) -> set[str] | None:
        found = git(self.root, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                    "--", str(base))  # fmt: skip
        if found is None:
            return None
        return {name for name in found.split("\0") if name and (self.root / name).is_file()}

    def _walk(self, base: Path) -> set[str]:
        names: set[str] = set()
        for folder, folders, files in os.walk(base):
            folders[:] = [name for name in folders if name not in _SKIP]
            here = Path(folder).relative_to(self.root)
            names.update((here / name).as_posix() for name in files)
            if len(names) > MAX_WALK:
                break
        return names

    def _similar(self, path: Path) -> str:
        close = [name for name in self.files() if name.rsplit("/", 1)[-1] == path.name][:3]
        return f". Did you mean {', '.join(close)}?" if close else ""


def known_secrets(
    root: Path, home: Path, env: Mapping[str, str], extra: Iterable[str] = ()
) -> set[str]:
    """Every credential value tupai can find, so that none of them reaches the model.

    That is the values in credential files in the project, ignored ones included, in the
    person's own credential files, and in variables named like credentials.
    """
    values = {value for value in extra if value} | secret_variables(env)
    for path in [*_secret_files(root), *(home / name for name in HOME_FILES)]:
        values |= secret_values(_read_small(path))
    return values


def _secret_files(root: Path) -> list[Path]:
    found: list[Path] = []
    seen = 0
    for folder, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name not in _SKIP]
        here = Path(folder)
        found += [
            here / n for n in files if is_secret_file((here / n).relative_to(root).as_posix())
        ]
        seen += len(files)
        if seen > MAX_WALK or len(found) > 200:
            break
    return found


def _read_small(path: Path) -> str:
    try:
        data = path.read_bytes()[: 256 * 1024]
    except OSError:
        return ""
    return "" if b"\0" in data[:8192] else data.decode("utf-8", "replace")


def git(root: Path, *args: str) -> str | None:
    """Run a read-only git command with repo-supplied hooks and monitors off. None if it fails."""
    command = ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args]
    try:
        done = subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            timeout=20,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None
