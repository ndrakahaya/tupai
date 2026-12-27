# Changelog

## 0.1.4 (2026-12-27)

- The values in `.env` and other credential files in the project, in your own credential files such
  as `~/.netrc` or `~/.aws/credentials`, and in variables named like credentials are now blanked in
  everything the model sees, command output included. A command that reads `.env` in a roundabout
  way no longer shows its values to the model. Thanks to Deep (deeponailabs on X) for pointing out
  the gap.

## 0.1.3 (2026-12-27)

- First evaluation results with a live model: 7 of 8 tasks with `glm-5.3-flash-uncensored` on Malibu
- `tupai doctor` tries a busy provider five times instead of twice

## 0.1.2 (2026-12-26)

- More patience with busy providers: eight tries instead of five, and the waits grow even if the
  provider keeps asking for one second
- `evals/docker.sh` runs the evaluation tasks in a container and survives a lost connection
- Evaluation runs save each result as it comes and can be continued. A provider that is full or out
  of quota no longer counts as a failed task
- First edit with a live model: `glm-5.3-flash-uncensored` on Malibu

## 0.1.1 (2026-12-24)

- Fixed: Malibu keys with a dash or an underscore in them were not blanked when they appeared in a
  file or in command output. The key tupai itself uses was always blanked.
- `tupai doctor` says when it had to wait for a busy provider, and times both requests, so a slow
  start can be told from a slow model
- First check against a live provider: Malibu with `glm-5.3-flash-uncensored`

## 0.1.0 (2026-12-23)

The first release.

- Chat and one-shot use, with `--print` and `--json` for scripts
- Six tools: read, list, search, edit, write, run
- Four modes, from read-only to asking only before risky commands
- `--verify`: a check that has to pass before a task is done
- `undo` for the edits of a turn, and sessions that can be continued
- Append-only requests that keep the provider's prompt cache warm
- Compaction before a provider's limits on messages, tool calls or tokens are reached
- Presets for Malibu, DeepSeek, OpenRouter and Ollama, and any other OpenAI-compatible address
- Costs per turn from Malibu's rate card, and a spending limit
- MCP servers over stdio
- `demo` and `doctor` commands
- Eight evaluation tasks and a cost simulation
- Interface in English and Indonesian
