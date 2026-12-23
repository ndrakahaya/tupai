"""Events the agent emits. A terminal shows them, `--json` prints them, tests read them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Event:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)


Sink = Callable[[Event], None]
