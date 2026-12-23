import json
import subprocess
import sys


def todo(*args):
    command = [sys.executable, "todo.py", *args]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


assert todo() == '[ ] buy "good" bread\n[x] water the plants\n[ ] call Dewi\n'
assert todo("--open") == '[ ] buy "good" bread\n[ ] call Dewi\n'
bread, plants, call = (
    {"title": 'buy "good" bread', "done": False},
    {"title": "water the plants", "done": True},
    {"title": "call Dewi", "done": False},
)
assert json.loads(todo("--json")) == [bread, plants, call]
assert json.loads(todo("--json", "--open")) == [bread, call]
