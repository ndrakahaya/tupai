"""What the provider serves: context windows and prices, fetched once a day."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .api import ApiError, ChatClient, Usage
from .journal import write_atomic

MAX_AGE = 24 * 3600


@dataclass(frozen=True, slots=True)
class Price:
    """US dollars per million tokens."""

    input: float
    cached: float
    output: float

    def cost(self, usage: Usage) -> float:
        fresh = max(0, usage.prompt - usage.cached_billed)
        total = fresh * self.input + usage.cached_billed * self.cached
        return (total + usage.completion * self.output) / 1_000_000


@dataclass(frozen=True, slots=True)
class Model:
    id: str
    context: int = 0
    tools: bool | None = None
    price: Price | None = None


class Catalog:
    """Loads in the background, so it never delays the first reply."""

    def __init__(self, client: ChatClient, cache: Path) -> None:
        self.client = client
        self.cache = cache / f"catalog-{client.provider.name}.json"
        self._data: dict[str, Any] = {}
        self._thread = threading.Thread(target=self._load_quietly, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _load_quietly(self) -> None:
        try:
            self._data = self._cached() or self.load()
        except (ApiError, OSError):
            self._data = {}

    def _cached(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.cache.read_bytes())
        except (OSError, ValueError):
            return None
        fresh = data.get("url") == self.client.provider.base_url
        return data if fresh and time.time() - data.get("at", 0) < MAX_AGE else None

    def load(self) -> dict[str, Any]:
        """Ask the provider now, and remember the answer."""
        provider = self.client.provider
        data: dict[str, Any] = {
            "at": time.time(),
            "url": provider.base_url,
            "models": self.client.get("/models"),
        }
        if provider.rate_card:
            try:
                data["rates"] = self.client.get(provider.rate_card)
            except ApiError:
                data["rates"] = {}
        self._data = data
        write_atomic(self.cache, json.dumps(data).encode())
        return data

    def find(self, name: str, wait: float = 0.0) -> Model:
        """What is known about a model. Unknown fields stay empty."""
        if self._thread.is_alive():
            self._thread.join(wait)
        models = list(self.models())
        exact = (model for model in models if model.id == name)
        close = (model for model in models if _bare(model.id) == _bare(name))
        return next(exact, None) or next(close, None) or Model(name, price=self._price(name))

    def models(self) -> Iterator[Model]:
        listed = self._data.get("models")
        for entry in listed.get("data") or () if isinstance(listed, dict) else ():
            if not isinstance(entry, dict) or not entry.get("id"):
                continue
            if entry.get("available") is False:
                continue
            abilities = entry.get("capabilities")
            abilities = abilities if isinstance(abilities, dict) else {}
            context = abilities.get("context_length") or entry.get("context_length") or 0
            yield Model(
                id=str(entry["id"]),
                context=context if isinstance(context, int) else 0,
                tools=abilities.get("tools"),
                price=self._price(str(entry["id"])),
            )

    def _price(self, name: str) -> Price | None:
        card = self._data.get("rates") or {}
        rows = card.get("rows")
        if not isinstance(rows, dict):
            return None
        # Rates are in credits per million tokens, and a million credits cost this many dollars.
        unit = float(card.get("usd_per_million_credits") or 1) / 1_000_000
        for key, row in rows.items():
            if _bare(key) == _bare(name):
                try:
                    return Price(
                        input=row["prompt_rate_per_mtok"] * unit,
                        cached=row["prompt_cache_hit_rate_per_mtok"] * unit,
                        output=row["completion_rate_per_mtok"] * unit,
                    )
                except (KeyError, TypeError):
                    return None
        return None


def _bare(name: str) -> str:
    """Model IDs come with and without a vendor prefix, in any case."""
    return name.rsplit("/", 1)[-1].lower()
