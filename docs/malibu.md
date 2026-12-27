# tupai on Malibu

[Malibu](https://malibu.tech) is an OpenAI-compatible router and tupai's default provider.

```sh
export MALIBU_API_KEY=mp_...   # from https://malibu.tech/console/keys
tupai doctor
tupai
```

If you set up Malibu before with its `SETUP.md`, tupai finds the key in `~/.config/malibu/api_key`.

The default model, `deepseek-v4.1-flash-1214`, is a paid one. The free daily allowance
covers `glm-5.3-flash-uncensored`, so you can start with that:

```sh
tupai -m glm-5.3-flash-uncensored
```

On tupai's evaluation tasks, 1214 passed 8 of 8 and GLM 7 of 8
([results](../evals/README.md#results)).

`tupai models` lists everything Malibu serves, with context sizes and current prices.

## What tupai does for Malibu

These follow Malibu's documentation as of December 2026.

| Malibu documents | So tupai |
|---|---|
| At most [256 messages, 128 tool calls and 1 MiB of tool results](https://malibu.tech/docs/agentic/tool-calling) per request | compacts the conversation at about 90% of the first two and 80% of the third |
| At most 256 KiB for one tool result | cuts larger ones and tells the model |
| A [conversation tag](https://malibu.tech/docs/guides/sticky-conversations) that prefers the provider with the warm cache | sends one `X-MacProvider-Conversation` tag per session, and [keeps the prefix identical](cache.md) |
| [Two kinds of cached tokens](https://malibu.tech/docs/api/usage-object): reused, and reused at a discount | shows the first and prices only the second |
| A public [rate card](https://api.malibu.tech/v1/rate-card?include_routed=1) | reads it once a day, to show what a turn cost and to enforce `--max-cost` |
| `parallel_tool_calls: true` to get several calls in one reply | asks for it, so that independent reads take one step |
| `tool_choice: "none"` is refused | never sends `tool_choice` |
| Calls from a stream that ended in `malformed_tool_call` must not run | drops the reply and asks again, twice at most |
| [`retryable` and `Retry-After`](https://malibu.tech/docs/api/chat-completions) on errors | follows both, and gives up at once if the wait is longer than 90 seconds |
| Reasoning models that expect their reasoning back | returns `reasoning_content` with every request |

The limits live in [`providers.py`](../src/tupai/providers.py). If Malibu changes one, that file is
the only place to edit.

## Checking it

`tupai doctor` makes two small requests and reports on streaming, tool calls, tool results and the
prompt cache. This is from a run on 24 December 2026, with tupai 0.1.0 on an Ubuntu server:

```text
$ tupai doctor -m glm-5.3-flash-uncensored
✓ Python        3.12.3
✓ git           optional, for listing files
✓ API key       found for malibu
✓ Model         glm-5.3-flash-uncensored · 200,000 tokens of context · $0.096 in, $0.024 cached, $0.32 out
✓ Streaming     first token after 45.4s
✓ Tool calls    add({"a":1234,"b":4321})
✓ Tool results  read back correctly
✓ Prompt cache  1244 of 1278 prompt tokens on the second request
```

The first token took long in that run. Since 0.1.1, `doctor` also times the second request and says
when it had to wait for a busy provider, which shows where the time goes.

The output is the most useful thing to put in a bug report. It does not contain your key.

## Before you use it on private code

Your prompts contain your code, and Malibu passes requests on to other providers. Read its
[trust disclosure](https://malibu.tech/docs/network/trust-disclosure) before you send anything you
could not share.

tupai is not affiliated with Malibu.
