<p align="center">
  <img src="assets/banner.svg" alt="tupai: a pixel squirrel leaping over a row of cached blocks" width="860">
</p>

# tupai

**A small coding agent for your terminal, made for fast and cheap open models.**

[![CI](https://github.com/ndrakahaya/tupai/actions/workflows/ci.yml/badge.svg)](https://github.com/ndrakahaya/tupai/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-d67634)
![No dependencies](https://img.shields.io/badge/dependencies-none-d67634)
[![MIT license](https://img.shields.io/badge/license-MIT-d67634)](LICENSE)

[Bahasa Indonesia](README.id.md)

tupai reads your code, makes the change, runs your tests and keeps working until they pass. It is
plain Python with no dependencies, and it works with OpenAI-compatible APIs. The default is
[Malibu](https://malibu.tech) with DeepSeek V4.1 Flash 1214.

![A recording of tupai demo: it reads two files, asks before an edit, sees the check fail, fixes its own mistake, and the check passes](assets/demo.gif)

<sub>The model in this recording is a script, so anyone can replay it without an API key. The tools,
the approval prompt and the failing check are real.</sub>

## Try it

```sh
# The demo above. No API key.
uvx --from git+https://github.com/ndrakahaya/tupai tupai demo

# With a real model
uv tool install git+https://github.com/ndrakahaya/tupai  # or: pipx install git+https://...
export MALIBU_API_KEY=mp_...                             # from https://malibu.tech/console/keys
tupai doctor                                             # can this model drive the agent?
tupai                                                    # start in your project
```

You need Python 3.11 or newer, on Linux or macOS. On Windows, use WSL.

## What is different about it

> *Sepandai-pandai tupai melompat, akhirnya jatuh juga.*<br>
> However well the squirrel leaps, one day it falls. (Indonesian proverb)

Fast open models leap well. They are cheap enough to call hundreds of times for one task, and they
fall more often than the big ones. tupai is built around those two facts.

### It hoards cache hits

Providers charge much less for the part of a prompt they have already seen. For DeepSeek V4.1 Flash
1214 on Malibu it is about 50 times less, as of December 2026. The discount ends at the first byte
that changed, so tupai does not change any: the system prompt and the tool list are fixed when a
session starts, history only grows at the end, and every step carries the same conversation tag so
that it can reach the same warm cache.

Sending less text is not the same as paying less. Here is one 60-step session, priced three ways:

| History | Tokens sent | From cache | Cost |
|---|--:|--:|--:|
| Append-only, as tupai does it | 3.08M | 97% | $0.016 |
| Old tool results trimmed, last 5 kept | 0.69M | 32% | $0.047 |
| A clock in the system prompt | 3.08M | 1% | $0.302 |

Trimming looks thrifty and costs three times as much, because each trim moves everything behind it.
The table is a simulation on tupai's real requests, and `python -m evals.cache` reproduces it.
[How it works](docs/cache.md)

### It catches the falls

Give tupai a check, and a task is not done until the check passes:

```sh
tupai --verify "pytest -q" "make the date parser accept ISO weeks"
```

tupai runs the check itself after the model has edited something, sends a failure back up to three
times, and says so plainly if it still fails. `/undo` takes back everything the last turn edited,
without touching git.

### It forgives slips and never guesses

| When the model | tupai |
|---|---|
| gets the indentation of an edit wrong | corrects it, if exactly one place fits |
| quotes code that is not in the file | refuses, and shows the closest lines |
| sends JSON with a trailing comma or raw newlines | repairs the syntax |
| sends JSON that was cut off | runs nothing, because half a file is worse than none |
| writes a tool call into its text, as DeepSeek and Hermes-style models sometimes do | runs it, with the same approvals |
| thinks and then says nothing | asks it to go on |
| repeats a call that keeps giving the same result | points that out, then stops |

### It knows its provider

Malibu documents a limit of 256 messages and 128 tool calls per request, so tupai compacts the
conversation before it gets there. It also reads Malibu's rate card to show what a turn cost, and
tells reused tokens from discounted ones. [Everything it does for Malibu](docs/malibu.md)

## Everyday use

| Command | What it does |
|---|---|
| `tupai` | chat in the current project |
| `tupai "task"` | do one task and exit |
| `git diff \| tupai -p "review this"` | print only the answer |
| `tupai --json "task"` | print events as JSON lines, for scripts |
| `tupai --continue` | pick up the last session |
| `tupai undo` | take back the last edits |
| `tupai models flash` | list models with context sizes and prices |

The mode decides what happens without asking. Set it with `--mode`, or `/mode` in a chat.

| Mode | Reads | Edits | Commands |
|---|---|---|---|
| `plan` | yes | no | no |
| `ask`, the default | yes | asks | asks |
| `edit` | yes | yes | asks |
| `auto` | yes | yes | yes, but asks before risky ones |

`--max-cost 0.10` stops at ten cents, as long as tupai knows the model's price. It follows your
project's `AGENTS.md`, can use MCP servers, and has its interface in English and Indonesian.
[All settings](docs/configuration.md)

## Safety

- File tools stay inside the project folder. They do not follow links out of it or touch `.git`.
- `.env` files, private keys and the like are never opened. Strings that look like keys are blanked
  in files, command output and piped input before they are sent. Commands do not inherit your tokens.
- A project cannot loosen your settings. It can suggest a check, which you approve once. If the
  command changes, tupai asks again.
- The approval prompt shows exactly what will run, with hidden characters made visible.
- There is no telemetry. tupai itself talks only to your model provider.

Approval is the boundary. Commands are not sandboxed, so keep `auto` for containers and throwaway
checkouts. [SECURITY.md](SECURITY.md) lists the known gaps.

## Status

This is version 0.1, and it is new. The tests drive the whole agent against a local server that
speaks the same protocol. They run on Linux with every change, and on macOS from time to time.

On 24 December 2026, `tupai doctor` passed on Malibu with `glm-5.3-flash-uncensored`: streaming, tool
calls and tool results work, and 1,244 of the 1,278 prompt tokens in the second request came from
cache. The same model then found and fixed a one-line bug. Other models, the default one included,
and other providers have not been tried yet. Please
[open an issue](https://github.com/ndrakahaya/tupai/issues) with your output, good or bad.

There are no benchmark results yet. [Eight evaluation tasks](evals/README.md) are ready to run,
among them a file with planted instructions and a password lying around. Next up:

- results for open models, starting with DeepSeek V4.1 Flash 1214
- an operating-system sandbox for `auto` mode
- image input

## Contributing

Bug reports, provider reports and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) has
the setup, which is one command, and the two rules: no dependencies, and nothing that breaks the
prompt cache.

MIT license. tupai is an independent project and is not affiliated with Malibu or DeepSeek.
