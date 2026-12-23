# Contributing

Bug reports, provider reports and pull requests are welcome, in English or Indonesian.

## Setup

```sh
git clone https://github.com/ndrakahaya/tupai && cd tupai
uv sync                   # or: pip install -e . mypy==2.3.1 pytest==9.1.1 ruff==0.16.9
```

## Before you open a pull request

```sh
uv run ruff check . && uv run ruff format .
uv run mypy
uv run pytest             # about 20 seconds, no network, no API key
uv run python -m evals.run --check
```

## Two rules

1. **No dependencies.** tupai runs on the standard library. That keeps it quick to install, easy to
   read through, and hard to attack through a package.
2. **Never disturb the prefix.** A request has to start with the exact content of the one before it.
   Anything that changes per step, such as a clock, belongs at the end or nowhere.
   [Why](docs/cache.md)

A bug fix comes with a test that fails without it. `tests/conftest.py` has a `start` fixture that runs
the real agent against a scripted model in a few lines:

```python
def test_reads_a_file(start):
    h = start([Step(calls=[("read_file", {"path": "app.py"})]), Step("Done.")])
    assert h.run("look").text == "Done."
    assert h.results()[0].startswith("1\tdef greet")
```

## Reporting how a provider behaves

Run `tupai doctor --provider NAME -m MODEL` and paste the output into an issue. It does not contain
your key. "Works fine" is useful too.

## Where things are

| File | Job |
|---|---|
| `agent.py` | the loop: ask, run tools, check, repeat |
| `context.py` | the system prompt, limits and compaction |
| `api.py`, `providers.py` | the streaming client, and what each provider needs |
| `repair.py`, `edits.py` | understanding calls and edits that are slightly off |
| `tools.py`, `workspace.py`, `shell.py` | what the model can do, and where |
| `policy.py`, `credentials.py` | what needs approval, and what stays private |
| `journal.py`, `session.py` | undo and saved sessions |
| `ui.py`, `markdown.py`, `i18n.py` | the terminal |
| `scripted.py`, `demo.py` | the stand-in model behind the demo and the tests |
