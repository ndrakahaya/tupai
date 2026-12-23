# Why tupai never edits its history

An agent sends the whole conversation with every step. In a 60-step session the first file it read
goes over the wire 60 times. Whether that is a problem depends on one thing: whether the provider
still has it in its prompt cache.

A prompt cache compares a request with earlier ones from the first byte and stops at the first
difference. Everything before that point is cheap. Everything after it is full price, even if the
same text appears a little further on. So the order of a request matters more than its size.

## What tupai does

1. **The start never changes.** The system prompt, with your `AGENTS.md`, the date and the branch, is
   built once per session and stored with it. Editing `AGENTS.md` halfway through does not disturb a
   running session. The tool list is fixed too, and MCP tools are sorted by name.
2. **History only grows.** Tool results are not trimmed, summarized or reordered between steps. Notes
   from tupai, such as a failed check, are added at the end like any other message.
3. **Modes do not change the request.** In `plan` mode the editing tools are still listed, and using
   one returns a refusal. Taking them out of the list would empty the cache.
4. **One session, one tag.** Where a provider supports sticky conversations, every step carries the
   same tag, so it can reach the machine that holds the cache.
5. **Compaction is rare and complete.** When the conversation nears a limit, tupai asks for a summary
   once and starts a new history. The request for the summary is the old conversation plus one
   message, so even that one is read from cache.

The tests enforce this. `assert_append_only` in `tests/test_agent.py` fails if any request does not
start with the exact content of the one before it, across tool calls, failed checks, several turns,
and a session that was closed and resumed.

## What it is worth

`python -m evals.cache` lets a scripted model read 60 files, records the requests tupai builds, and
prices the same session three ways with the Malibu rates for `deepseek-v4.1-flash-1214` of
20 December 2026: $0.099 per million fresh prompt tokens and $0.002 per million cached ones.

| History | Tokens sent | From cache | Cost |
|---|--:|--:|--:|
| Append-only, as tupai does it | 3.08M | 97% | $0.016 |
| Old tool results trimmed, last 5 kept | 0.69M | 32% | $0.047 |
| A clock in the system prompt | 3.08M | 1% | $0.302 |

Trimming sends less than a quarter of the tokens and costs three times as much. A clock that changes
every step costs almost twenty times as much, and it is easy to add one by accident.

## The limits of this

- It is a simulation. It assumes a cache that keeps every matching prefix. Real ones are best effort,
  expire after a while, and work in blocks, so real savings are smaller. The summary line after each
  turn shows what your provider reported.
- It covers prompt tokens only. Output costs the same in all three cases.
- The advantage depends on the discount. If cached tokens cost half as much as fresh ones, trimming
  would win this comparison.
- A long history has a price besides money. Models get slower and less precise as it grows, which is
  why tupai compacts at 160,000 tokens even if the model could take a million.
