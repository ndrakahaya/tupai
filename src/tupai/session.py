"""Sessions on disk: one folder each, with an append-only transcript."""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .api import Message
from .errors import ConfigError


@dataclass(frozen=True, slots=True)
class Summary:
    id: str
    root: str
    title: str
    updated: float


class Session:
    def __init__(self, folder: Path, root: Path) -> None:
        self.folder = folder
        self.root = root
        self.messages: list[Message] = []

    @property
    def id(self) -> str:
        return self.folder.name

    @property
    def undo_folder(self) -> Path:
        return self.folder / "undo"

    def add(self, *messages: Message) -> None:
        self.messages.extend(messages)
        self._write(messages)

    def replace(self, messages: list[Message]) -> None:
        """Start the history over after compaction. The old lines stay in the transcript."""
        self.messages = list(messages)
        self._write([{"compacted": True}, *messages])

    def _write(self, rows: Any) -> None:
        if not self.folder.exists():
            self.folder.mkdir(parents=True, mode=0o700)
            meta = {"root": str(self.root), "created": time.time()}
            (self.folder / "session.json").write_text(json.dumps(meta), "utf-8")
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
        with os.fdopen(os.open(self.folder / "messages.jsonl", flags, 0o600), "ab") as file:
            for row in rows:
                line = json.dumps(row, ensure_ascii=False).encode("utf-8", "replace")
                file.write(line + b"\n")


class SessionStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def create(self, root: Path) -> Session:
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
        return Session(self.folder / name, root)

    def open(self, session_id: str) -> Session:
        folder = self.folder / session_id
        if "/" in session_id or not (folder / "messages.jsonl").is_file():
            raise ConfigError(f"there is no session {session_id}. Run `tupai sessions`.")
        session = Session(folder, Path(json.loads((folder / "session.json").read_text())["root"]))
        for row in _rows(folder / "messages.jsonl"):
            if row.get("compacted"):
                session.messages = []
            elif "role" in row:
                session.messages.append(row)
        with (folder / "messages.jsonl").open("rb+") as log:
            # End a line that a crash cut short, or the next message would be lost with it.
            if log.seek(0, os.SEEK_END) and log.seek(-1, os.SEEK_CUR) and log.read(1) != b"\n":
                log.write(b"\n")
        return session

    def latest(self, root: Path) -> Session:
        for summary in self.list():
            if summary.root == str(root):
                return self.open(summary.id)
        raise ConfigError("there is no earlier session in this folder")

    def list(self) -> list[Summary]:
        found = []
        for log in self.folder.glob("*/messages.jsonl"):
            try:
                root = str(json.loads((log.parent / "session.json").read_text())["root"])
            except (OSError, ValueError, KeyError):
                continue
            users = (row["content"] for row in _rows(log) if row.get("role") == "user")
            title = " ".join(str(next(users, "")).split())
            found.append(Summary(log.parent.name, root, title, log.stat().st_mtime))
        return sorted(found, key=lambda summary: summary.updated, reverse=True)


def _rows(path: Path) -> Iterator[dict[str, Any]]:
    with path.open("rb") as file:
        for line in file:
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a crash can cut the last line short
            if isinstance(row, dict):
                yield row
