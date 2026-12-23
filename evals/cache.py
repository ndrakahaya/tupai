"""What history handling does to the bill, measured on tupai's real requests.

    python -m evals.cache

A scripted model reads one file per step, so the agent builds exactly the requests it would
send to a provider. The same session is then priced three ways: as tupai sends it, with old
tool results trimmed before each step, and with a clock in the system prompt. The cache is
modelled the way providers describe theirs: tokens are discounted for as long as a request
matches the previous one from the first byte. Real caches are best effort, so real savings are
somewhat smaller. No API key is needed.
"""

from __future__ import annotations

import json
import keyword
import os.path
import random
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tupai.api import Usage
from tupai.app import App
from tupai.catalog import Price
from tupai.config import Config, Paths
from tupai.providers import Provider
from tupai.scripted import ScriptedApi, Step

STEPS = 60
KEEP = 5
# deepseek-v4.1-flash-1214 in Malibu's rate card of 2026-12-20, in dollars per million tokens.
PRICE = Price(input=0.099, cached=0.002, output=0.395)

Messages = list[dict[str, Any]]


def record() -> list[dict[str, Any]]:
    """The requests of one session: every step reads another file, then the model sums up."""
    rng = random.Random(0)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "project"
        root.mkdir()
        for number in range(STEPS):
            lines = (" ".join(rng.choices(keyword.kwlist, k=11)) for _ in range(100))
            (root / f"part_{number}.txt").write_text("\n".join(lines), "utf-8")
        reads = [
            Step(
                thinking="Next, the part after this one, to see whether it uses the old name.",
                calls=[("read_file", {"path": f"part_{number}.txt"})],
            )
            for number in range(STEPS - 1)
        ]
        with ScriptedApi([*reads, Step("None of them use it.")]) as api:
            provider = Provider("scripted", api.base_url)
            config = Config(provider, "scripted", max_steps=STEPS)
            state = Paths(Path(folder), Path(folder) / "state")
            App(config, root, state, lambda event: None).run("Which parts use the old name?")
            return api.requests


def append_only(messages: Messages, step: int) -> Messages:
    return messages


def trimmed(messages: Messages, step: int) -> Messages:
    results = [message for message in messages if message["role"] == "tool"]
    old = {id(message) for message in results[:-KEEP]}
    return [
        {**message, "content": "[old result removed]"} if id(message) in old else message
        for message in messages
    ]


def clocked(messages: Messages, step: int) -> Messages:
    clock = f"Time: 10:{step:02d}\n"
    return [{**messages[0], "content": clock + messages[0]["content"]}, *messages[1:]]


def bill(requests: list[dict[str, Any]], change: Callable[[Messages, int], Messages]) -> Usage:
    total, previous = Usage(), ""
    for step, request in enumerate(requests):
        text = json.dumps([request["tools"], change(request["messages"], step)])
        cached = len(os.path.commonprefix([text, previous])) // 4
        total += Usage(prompt=len(text) // 4, cached=cached, cached_billed=cached)
        previous = text
    return total


def compare() -> list[tuple[str, Usage, float]]:
    requests = record()
    ways = (
        ("Append-only, as tupai does it", append_only),
        (f"Old tool results trimmed, last {KEEP} kept", trimmed),
        ("A clock in the system prompt", clocked),
    )
    usages = ((name, bill(requests, change)) for name, change in ways)
    return [(name, usage, PRICE.cost(usage)) for name, usage in usages]


def main() -> None:
    print(f"{STEPS} steps, prompt tokens only\n")
    print("| History | Tokens sent | From cache | Cost |")
    print("|---|--:|--:|--:|")
    for name, usage, cost in compare():
        share = 100 * usage.cached / usage.prompt
        print(f"| {name} | {usage.prompt / 1e6:.2f}M | {share:.0f}% | ${cost:.3f} |")


if __name__ == "__main__":
    main()
