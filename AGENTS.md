# Working on tupai

A coding agent in plain Python 3.11+, standard library only. Read `CONTRIBUTING.md` for the map of
the code.

- Check your work: `ruff check . && ruff format --check . && mypy && python -m pytest`.
- Do not add dependencies.
- Requests are append-only. Never edit, trim or reorder messages that were already sent, and put
  nothing in the system prompt that changes during a session. `assert_append_only` in
  `tests/test_agent.py` guards this.
- Errors for the model are `ToolError`: say what went wrong and what to do next, in one or two
  sentences. Errors for the person are `ConfigError`.
- Interface text goes in `i18n.py`, in both languages.
- Text from the model, files or commands goes through `visible()` or `prose()` before it is printed.
- Do not edit files in `evals/tasks/*/start`. Their bugs are the point.
