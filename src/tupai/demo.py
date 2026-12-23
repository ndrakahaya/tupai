"""`tupai demo`: watch the agent work without an API key.

The model is scripted. The rest is what you get with a real one: the HTTP client, the tools,
the approval prompt, the check after each edit, and undo.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from .scripted import ScriptedApi, Step

TASK = "Restocking an item loses the stock we already had. Fix it."
CHECK = "python3 -m unittest -q"

FILES = {
    "inventory.py": '''\
"""Stock levels for a small shop."""


class Inventory:
    def __init__(self):
        self.items = {}

    def restock(self, name, amount):
        self.items[name] = amount

    def sell(self, name, amount):
        if self.items.get(name, 0) < amount:
            raise ValueError(f"not enough {name}")
        self.items[name] -= amount
''',
    "test_inventory.py": """\
import unittest

from inventory import Inventory


class InventoryTest(unittest.TestCase):
    def test_first_delivery(self):
        shop = Inventory()
        shop.restock("walnuts", 5)
        self.assertEqual(shop.items["walnuts"], 5)

    def test_second_delivery_adds_up(self):
        shop = Inventory()
        shop.items = {"walnuts": 5}
        shop.restock("walnuts", 3)
        self.assertEqual(shop.items["walnuts"], 8)

    def test_cannot_sell_more_than_there_is(self):
        with self.assertRaises(ValueError):
            Inventory().sell("walnuts", 1)
""",
}

_FIRST = "        self.items[name] += amount"
_SECOND = "        self.items[name] = self.items.get(name, 0) + amount"

STEPS = [
    Step(
        thinking="Let me look at the code and its tests before changing anything. ",
        calls=[
            ("read_file", {"path": "inventory.py"}),
            ("read_file", {"path": "test_inventory.py"}),
        ],
    ),
    Step(
        text="`restock()` overwrites the count instead of adding to it.",
        calls=[
            (
                "edit_file",
                {
                    "path": "inventory.py",
                    "old": "        self.items[name] = amount",
                    "new": _FIRST,
                },
            )
        ],
    ),
    Step(text="Restocking now adds to the stock that was there."),
    Step(
        thinking="The first delivery of an item has no count to add to, so += fails. ",
        calls=[("edit_file", {"path": "inventory.py", "old": _FIRST, "new": _SECOND})],
    ),
    Step(
        text=(
            "Fixed. `restock()` replaced the count; now it adds to it. My first version broke on "
            "items that were never stocked, which the check caught, so a missing item counts as "
            "zero. All three tests pass."
        )
    ),
]


def script(request: dict[str, Any], steps: list[Step]) -> Step:
    """The next reply, or a graceful end if the person turned an edit down."""
    last = request["messages"][-1]
    if last["role"] == "tool" and last["content"].startswith("Not run"):
        steps.clear()
        return Step(text="All right, I left the file as it was.")
    return steps.pop(0) if steps else Step(text="That is the end of the script.")


def scripted_api(*, delay: float) -> ScriptedApi:
    steps = list(STEPS)
    return ScriptedApi(lambda request: script(request, steps), delay=delay)


def make_project(parent: Path | None = None) -> Path:
    if shutil.which("python3") is None:
        raise RuntimeError("the demo runs its tests with python3, which is not on your PATH")
    folder = Path(tempfile.mkdtemp(prefix="tupai-demo-", dir=parent))
    for name, content in FILES.items():
        (folder / name).write_text(content, "utf-8")
    return folder
