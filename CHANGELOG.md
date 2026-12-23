# Changelog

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
