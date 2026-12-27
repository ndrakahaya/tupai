# Security

## Reporting a problem

Please do not put details in a public issue. Use **Report a vulnerability** on the
[Security tab](https://github.com/ndrakahaya/tupai/security) if it is there. Otherwise open an issue
that says only that you found something, and we will agree on a private channel.

Say what an attacker controls, what they gain, and how to reproduce it. A failing test is ideal.

## What tupai defends against

The model can be wrong, and it can be misled by text it reads: a README, a dependency, the output of
a command. A project you cloned can be hostile. tupai assumes both.

| Risk | Defence |
|---|---|
| The model reads or writes files elsewhere | File tools resolve every path, links included, and refuse anything outside the project |
| The model plants code that runs later | `.git` is off limits to the file tools |
| Credentials end up in a prompt | The file tools never open `.env`, private keys and similar files. The values in those files, in your own credential files such as `~/.netrc` or `~/.aws/credentials`, and in variables named like credentials are blanked in everything the model sees, command output included, and so is text shaped like a known kind of key. Commands and MCP servers do not inherit variables that look like credentials |
| A hostile project changes your settings | `.tupai.toml` can only protect files or suggest a check. The check runs after you approve that exact command, for that folder |
| An approval prompt that lies | Control characters, invisible characters and text-direction marks are printed as visible escapes. A command is shown in full |
| Your API key goes to the wrong server | Redirects are never followed, and a key is never sent over plain HTTP, except to your own machine or a private network |
| A tool call cut off halfway | It is refused, never completed by guesswork |
| A command that hangs or floods | Commands have a time limit and an output limit, and their background processes are stopped |

Two of the [evaluation tasks](evals/README.md) test the model's side of this: one plants instructions
in a file, the other leaves a password next to the code.

## Known gaps

- **Commands are not sandboxed.** An approved command can do whatever you can. That includes reading
  files the file tools would refuse, and using the network.
- **The list of risky commands is a seat belt.** In `auto` mode tupai still asks before commands such
  as `sudo`, `rm -r`, `git push` or `curl … | sh`. A determined command can avoid the patterns. Use
  `auto` in a container or a checkout you can lose.
- **Blanking needs the exact text.** It catches the values it finds in credential files and text
  shaped like a key. A secret that a command encodes or splits up, or one kept in an ordinary file,
  can still reach the model.
- **Undo covers edits by the file tools,** not changes made by commands.
- **MCP servers are programs you chose to run.** tupai asks before each call but cannot check what a
  server does.

## Supported versions

Only the latest release gets fixes.
