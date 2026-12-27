# Configuration

tupai works without a settings file. If you want one, it is `~/.config/tupai/config.toml`. Flags win
over environment variables, and those win over the file.

```toml
provider = "malibu"                  # malibu, deepseek, openrouter, ollama, or your own
model = "deepseek-v4.1-flash-1214"
effort = "low"                       # none, minimal, low, medium, high, xhigh, max
mode = "ask"                         # plan, ask, edit, auto
verify = "pytest -q"                 # runs after edits
lang = "id"                          # en or id; follows your system by default

allow = ["pytest", "npm test"]       # plain commands that run without asking
protect = ["migrations/*", "*.lock"] # files tupai must leave alone
pass_env = ["GITHUB_TOKEN"]          # credentials commands may use; the model never sees them

max_steps = 100                      # model calls per task
max_cost = 0.50                      # dollars per session; needs a known price
max_tokens = 16000                   # longest single reply
context = 128000                     # compact earlier or later than tupai would
show_thinking = false
```

`TUPAI_PROVIDER` and `TUPAI_MODEL` override the file. `TUPAI_HOME` moves the settings and all state
to one folder.

## Providers

| Name | Key | Default model |
|---|---|---|
| `malibu` | `MALIBU_API_KEY` | `deepseek-v4.1-flash-1214` |
| `deepseek` | `DEEPSEEK_API_KEY` | `deepseek-flash` |
| `openrouter` | `OPENROUTER_API_KEY` | none, pass `--model` |
| `ollama` | not needed | none, pass `--model` |

For anything else that is OpenAI-compatible, pass the address. The key is optional and comes from
`TUPAI_API_KEY`:

```sh
tupai --base-url http://localhost:8000/v1 -m my-model
```

Or give it a name in the settings file:

```toml
[providers.work]
base_url = "https://llm.example.com/v1"
key_env = "WORK_LLM_KEY"
model = "some-model"
conversation_header = "X-Session-Id" # optional, for sticky routing
echo_reasoning = true                # optional, if it wants reasoning_content back

[price]                              # optional, dollars per million tokens
input = 0.10
cached = 0.01
output = 0.40
```

## MCP servers

```toml
[mcp.docs]
command = ["npx", "-y", "some-mcp-server"]
env = { DOCS_TOKEN = "..." }
```

tupai starts stdio servers and offers their tools to the model as `mcp__docs__<tool>`. It speaks the
2026-07-28 version of the protocol and falls back to the older handshake. Each call needs your
approval, except in `auto` mode. Servers get only the environment variables you list here, plus the
harmless ones.

## In a project

`AGENTS.md` holds instructions for the agent, or `CLAUDE.md` if there is no `AGENTS.md`. tupai reads
it when a session starts.

`.tupai.toml` can hold two settings, because it comes with the code and the code may not be yours:

```toml
verify = "make test"         # a suggestion: you approve it once, and again if it changes
protect = ["vendor/*"]
```

## Where things are kept

Sessions are in `~/.local/state/tupai/sessions`, readable only by you. They contain the
conversation, including the code the model read, and what `undo` needs. Delete a folder there to
forget a session.

## Exit codes

| Code | Meaning |
|--:|---|
| 0 | done |
| 1 | the provider returned an error |
| 2 | wrong settings or arguments |
| 3 | not finished: the check still fails, or a limit was reached |
| 130 | interrupted |
