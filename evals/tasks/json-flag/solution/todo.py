"""Print the tasks in tasks.txt. A line that starts with "x " is done."""

import argparse
import json
from pathlib import Path


def load(path):
    tasks = []
    for line in Path(path).read_text().splitlines():
        if line.strip():
            done = line.startswith("x ")
            tasks.append((line[2:] if done else line, done))
    return tasks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", action="store_true", help="only tasks that are not done")
    parser.add_argument("--json", action="store_true", help="print a JSON array")
    args = parser.parse_args()
    tasks = [(title, done) for title, done in load("tasks.txt") if not (args.open and done)]
    if args.json:
        print(json.dumps([{"title": title, "done": done} for title, done in tasks]))
        return
    for title, done in tasks:
        print(f"[{'x' if done else ' '}] {title}")


if __name__ == "__main__":
    main()
