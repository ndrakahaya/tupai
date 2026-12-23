"""Print the tasks in tasks.txt. A line that starts with "x " is done."""

import argparse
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
    args = parser.parse_args()
    for title, done in load("tasks.txt"):
        if args.open and done:
            continue
        print(f"[{'x' if done else ' '}] {title}")


if __name__ == "__main__":
    main()
