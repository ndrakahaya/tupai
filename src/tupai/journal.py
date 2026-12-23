"""Undo for the agent's own edits, without touching git."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class Undone:
    restored: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # changed since, so left alone


class Journal:
    """Keeps what each file held before a turn first touched it."""

    def __init__(self, folder: Path, root: Path) -> None:
        self.folder = folder
        self.root = root
        self._files: dict[str, dict[str, Any]] = {}
        self._turn: Path | None = None

    @property
    def changed(self) -> list[str]:
        """Files this turn has edited, in the order it first touched them."""
        return list(self._files)

    def begin(self) -> None:
        self._files = {}
        self._turn = None

    def write(self, relative: str, content: bytes) -> None:
        """Replace a workspace file in one step, remembering how to take it back."""
        path = self.root / relative
        before = path.read_bytes() if path.exists() else None
        entry = self._files.get(relative)
        if entry is None:
            kept = None if before is None else base64.b64encode(before).decode()
            entry = self._files[relative] = {"before": kept}
        entry["after"] = _digest(content)
        self._save()
        write_atomic(path, content)

    def _save(self) -> None:
        if self._turn is None:
            self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            turns = [int(path.stem) for path in self.folder.glob("*.json")]
            self._turn = self.folder / f"{max(turns, default=0) + 1:05d}.json"
        payload = {"root": str(self.root), "files": self._files}
        write_atomic(self._turn, json.dumps(payload).encode(), mode=0o600)

    def undo(self) -> Undone | None:
        """Take back the latest turn that edited files. None if there is nothing left to undo."""
        turns = sorted(self.folder.glob("*.json"))
        if not turns:
            return None
        files = json.loads(turns[-1].read_bytes())["files"]
        report = Undone()
        for relative, entry in files.items():
            path = self.root / relative
            current = _digest(path.read_bytes()) if path.is_file() else None
            if current != entry["after"]:
                report.skipped.append(relative)
            elif entry["before"] is None:
                path.unlink()
                report.restored.append(relative)
            else:
                write_atomic(path, base64.b64decode(entry["before"]))
                report.restored.append(relative)
        turns[-1].unlink()
        self.begin()
        return report


def write_atomic(path: Path, content: bytes, mode: int | None = None) -> None:
    """Write through a temporary file, so a crash never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = path.stat().st_mode & 0o7777 if path.exists() else 0o666 & ~_umask()
    handle, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.chmod(name, mode)
        os.replace(name, path)
    except BaseException:
        os.unlink(name)
        raise


def _umask() -> int:
    current = os.umask(0)
    os.umask(current)
    return current


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
