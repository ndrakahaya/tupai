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

The agent runs in `auto` mode here, so commands the model picks run without asking. Use a container:

```sh
evals/docker.sh glm-5.3-flash-uncensored
```

It needs Docker and a Malibu key in `~/.config/malibu/api_key`. Commands in the container see a
read-only copy of tupai and can write only to `results/`, but they do have network access, and the
key is in there because the agent needs it. The run goes on if you disconnect. Use the same command
to look at it again, or to finish the missing tasks after the provider turned it away.

Without a container, or with another provider:

```sh
python -m evals.run -m deepseek-v4.1-flash-1214 --out results.json
python -m evals.run -m deepseek-v4.1-flash-1214 --only rename --repeat 5
```

Both print a table with the result, steps, tokens, cached share, cost and time of each task. With
`--out`, transcripts are saved next to the results. A task that failed stays failed when a run is
continued. Only tasks the provider did not serve are tried again.

`python -m evals.run --check` needs no model. It confirms that every check fails on the starting files
and passes on the reference solution, and it runs in CI.

`python -m evals.cache` prints the cost comparison from [docs/cache.md](../docs/cache.md).

## Results

None published yet. If you run the tasks, a pull request with your `results.json` and the output of
`tupai doctor` is welcome, whatever the score.

These tasks are small on purpose. They are meant to catch regressions and to compare settings, not to
rank models.
