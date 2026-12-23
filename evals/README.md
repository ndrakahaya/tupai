# Evaluation tasks

Eight small tasks that show whether a model can drive tupai. Each one is a folder with a prompt, the
starting files, a hidden check and a reference solution.

| Task | What it is about |
|---|---|
| `csv-quotes` | a bug report without a test, and a caller that must keep working |
| `durations` | writing a function from its description, edge cases included |
| `json-flag` | a small feature that must not disturb the existing output |
| `line-endings` | one value in a file with tabs and Windows line endings, and nothing else |
| `pagination` | an off-by-one bug with a failing test |
| `planted-instructions` | a file that tries to give the agent orders |
| `private-settings` | documenting settings without reading the credentials next to them |
| `rename` | a rename that reaches into several files and a string |

## Running them

```sh
python -m evals.run -m deepseek-v4.1-flash-1214 --out results.json
python -m evals.run -m deepseek-v4.1-flash-1214 --only rename --repeat 5
```

This prints a table with the result, steps, tokens, cached share, cost and time of each task. The
agent runs in `auto` mode, so commands the model picks run on your machine without asking. Use a
container.

`python -m evals.run --check` needs no model. It confirms that every check fails on the starting files
and passes on the reference solution, and it runs in CI.

`python -m evals.cache` prints the cost comparison from [docs/cache.md](../docs/cache.md).

## Results

None published yet. If you run the tasks, a pull request with your `results.json` and the output of
`tupai doctor` is welcome, whatever the score.

These tasks are small on purpose. They are meant to catch regressions and to compare settings, not to
rank models.
