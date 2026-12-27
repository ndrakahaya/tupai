"""The `tupai` command."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, TextIO

from . import __version__, demo, doctor
from .api import ApiError, ChatClient, advice
from .app import App
from .catalog import Catalog
from .config import EFFORTS, Config, Paths, load, trust
from .credentials import redact
from .errors import ConfigError
from .events import Event
from .i18n import LANGUAGES, Text, detect
from .journal import Journal
from .policy import MODES
from .providers import DEFAULT_PROVIDER, PRESETS, Provider
from .session import SessionStore
from .ui import BOLD, CYAN, DIM, GREEN, RED, YELLOW, JsonLines, Terminal, visible
from .workspace import known_secrets

DONE, FAILED, USAGE, UNFINISHED, INTERRUPTED = 0, 1, 2, 3, 130
MAX_PIPED = 400_000

EPILOG = """\
other commands:
  tupai demo        watch it work without an API key
  tupai doctor      check that your provider and model can drive it
  tupai models      list what the provider serves, with prices if it publishes them
  tupai sessions    list earlier sessions
  tupai undo        take back the last edits made in this folder

modes:
  plan  read only    ask   ask before edits and commands (default)
  edit  edit freely, ask before commands    auto  ask only before risky commands
"""

HELP = {
    "en": """\
/mode [plan|ask|edit|auto]  what runs without asking
/model NAME                 switch model
/verify [COMMAND|off]       command to run after edits
/undo                       take back the last edits
/compact                    shorten the conversation
/new                        start over with an empty conversation
/quit                       leave; `tupai --continue` picks it up again
End a line with \\ to keep typing on the next one. Ctrl+C stops the current turn.""",
    "id": """\
/mode [plan|ask|edit|auto]  apa yang boleh jalan tanpa bertanya
/model NAMA                 ganti model
/verify [PERINTAH|off]      perintah yang dijalankan setelah mengedit
/undo                       batalkan perubahan terakhir
/compact                    ringkas percakapan
/new                        mulai lagi dengan percakapan kosong
/quit                       keluar; lanjutkan dengan `tupai --continue`
Akhiri baris dengan \\ untuk menyambung ke baris berikutnya. Ctrl+C menghentikan giliran ini.""",
}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    commands: dict[str, Callable[[list[str]], int]] = {
        "demo": _demo,
        "doctor": _doctor,
        "models": _models,
        "sessions": _sessions,
        "undo": _undo,
    }
    if os.name == "nt":
        print("tupai needs Linux or macOS. On Windows, run it inside WSL.", file=sys.stderr)
        return USAGE
    for ending in (signal.SIGTERM, signal.SIGHUP):
        # Leave through the normal exit path, which also stops a command that is still running.
        signal.signal(ending, lambda number, frame: sys.exit(128 + number))
    try:
        if args and args[0] in commands:
            return commands[args[0]](args[1:])
        return _chat(args)
    except ConfigError as err:
        print(f"tupai: {err}", file=sys.stderr)
        return USAGE
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return INTERRUPTED
    except BrokenPipeError:
        # The reader went away, as in `tupai models | head`. Leave nothing to flush at exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return DONE


def _parser(command: str = "", description: str = "") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"tupai {command}".strip(),
        description=description or "A small, cache-first coding agent for the terminal.",
        epilog="" if command else EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-C", "--root", metavar="DIR", default=".", help="project folder")
    return parser


def _provider_options(parser: argparse.ArgumentParser) -> None:
    known = ", ".join(PRESETS)
    parser.add_argument("--provider", help=f"{known}, or one from your config file")
    parser.add_argument("--base-url", metavar="URL", help="any OpenAI-compatible API")
    parser.add_argument("-m", "--model", help="model ID")


def _chat(args: list[str]) -> int:
    parser = _parser()
    parser.add_argument("task", nargs="*", help="what to do; leave it out to chat")
    parser.add_argument("--version", action="version", version=f"tupai {__version__}")
    _provider_options(parser)
    parser.add_argument("--mode", choices=MODES, help="what runs without asking")
    parser.add_argument("--verify", metavar="CMD", help="run this after edits until it passes")
    parser.add_argument("--effort", choices=EFFORTS, help="how hard the model thinks")
    parser.add_argument("--max-steps", type=int, metavar="N", help="model calls per task")
    parser.add_argument("--max-cost", type=float, metavar="USD", help="stop at this cost")
    parser.add_argument("-p", "--print", action="store_true", help="print only the final answer")
    parser.add_argument("--json", action="store_true", help="print events as JSON lines")
    parser.add_argument("-c", "--continue", dest="resume_last", action="store_true",
                        help="continue the last session in this folder")  # fmt: skip
    parser.add_argument("--resume", metavar="ID", help="continue a session by its ID")
    parser.add_argument("--show-thinking", action="store_true", default=None,
                        help="show the model's reasoning")  # fmt: skip
    parser.add_argument("--lang", choices=sorted(LANGUAGES), help="interface language")
    options = parser.parse_args(args)

    root = _root(options.root)
    paths = Paths.find()
    names = ("provider", "base_url", "model", "mode", "verify", "effort", "max_steps", "max_cost",
             "show_thinking", "lang")  # fmt: skip
    config = load(root, paths, {name: getattr(options, name) for name in names}, os.environ)

    task = " ".join(options.task)
    if not sys.stdin.isatty():
        task = _with_piped(task, known_secrets(root, Path.home(), os.environ, [config.api_key]))
    scripted = options.print or options.json
    interactive = sys.stdin.isatty() and sys.stdout.isatty() and not scripted
    if not task and not interactive:
        parser.error("no task given")

    terminal = _terminal(config, sys.stderr if scripted else sys.stdout, show_text=not scripted)
    if config.suggested_verify:
        _settle_verify(config, root, paths, terminal, interactive)
    store = SessionStore(paths.sessions)
    session = None
    if options.resume:
        session = store.open(options.resume)
    elif options.resume_last:
        session = store.latest(root)
    if session and session.root != root:
        raise ConfigError(f"that session belongs to {session.root}")

    emit = JsonLines(sys.stdout) if options.json else terminal
    app = App(config, root, paths, emit, terminal.ask if interactive else None, session)
    _require_price(app)
    try:
        if not task:
            return _repl(app, terminal)
        code, text = _turn(app, terminal, task)
        if options.print and not options.json and text:
            print(text)
        return code
    finally:
        app.close()


def _turn(app: App, terminal: Terminal, prompt: str) -> tuple[int, str]:
    """Run one task and say how it went, as an exit code and the final answer."""
    try:
        turn = app.run(prompt)
    except ApiError as err:
        text = f"{err}. {advice(err, app.config.provider)}".strip()
        app.emit(Event("error", {"text": text, "status": err.status, "code": err.code}))
        return FAILED, ""
    if turn.status == "unverified":
        text = terminal.text("unverified", rounds=3, command=app.config.verify)
        app.emit(Event("notice", {"text": text}))
    codes = {"done": DONE, "interrupted": INTERRUPTED}
    return codes.get(turn.status, UNFINISHED), turn.text


def _repl(app: App, terminal: Terminal) -> int:
    text, config = terminal.text, app.config
    _load_history(app.paths)
    terminal.line(f"{terminal.paint('tupai', BOLD)} {terminal.paint(__version__, DIM)}")
    facts = {"model": config.model, "provider": config.provider.name, "mode": config.mode}
    terminal.line(terminal.paint(text("welcome", **facts), DIM))
    while True:
        try:
            line = _read_prompt(terminal)
        except EOFError:
            break
        except KeyboardInterrupt:
            terminal.line()
            continue
        if not line:
            continue
        if line in ("/quit", "/exit", "/q"):
            break
        if re.match(r"/[a-z]+(\s|$)", line):  # a path such as /etc/hosts is not a command
            _command(app, terminal, line)
        else:
            _turn(app, terminal, line)
    _save_history(app.paths)
    if app.session.messages:
        terminal.line(terminal.paint(text("bye"), DIM))
    return DONE


def _command(app: App, terminal: Terminal, line: str) -> None:
    name, _, value = line.partition(" ")
    value = value.strip()
    text = terminal.text
    if name == "/mode" and (value in MODES or not value):
        app.gate.mode = value or app.gate.mode
        terminal.line(text("mode", mode=app.gate.mode))
    elif name == "/model":
        app.config.model = value or app.config.model
        terminal.line(text("model_kept", model=app.config.model))
    elif name == "/verify":
        if value:
            app.config.verify = "" if value == "off" else value
        terminal.line(f"/verify {app.config.verify or 'off'}")
    elif name == "/undo":
        _report_undo(app.undo(), terminal)
    elif name == "/compact":
        try:
            app.agent.compact()
        except KeyboardInterrupt:
            terminal.line()
        terminal.line()
    elif name == "/new":
        app.start()
        terminal.line(text("new_session"))
    elif name == "/help":
        terminal.line(HELP[text.language])
    else:
        terminal.line(text("unknown_command"))


def _read_prompt(terminal: Terminal) -> str:
    # Colour codes are wrapped so that readline knows they take no space.
    mark = "\x01\x1b[1;36m\x02›\x01\x1b[0m\x02 " if terminal.color else "› "
    lines = [input(f"\n{mark}")]
    while lines[-1].endswith("\\"):
        lines[-1] = lines[-1][:-1]
        lines.append(input("  "))
    return "\n".join(lines).strip()


def _settle_verify(
    config: Config, root: Path, paths: Paths, terminal: Terminal, interactive: bool
) -> None:
    """A project may suggest a check, but it runs only once a person has seen it."""
    command = config.suggested_verify
    if interactive and terminal.confirm(terminal.text("trust", command=visible(command))):
        trust(paths, root, command)
        config.verify = command
    elif not interactive:
        terminal.line(terminal.text("trust_skipped", command=visible(command)))


def _require_price(app: App) -> None:
    config = app.config
    if not config.max_cost or config.price or app.catalog.find(config.model, wait=10).price:
        return
    raise ConfigError(
        f"--max-cost needs a price for {config.model}, and the provider does not publish one. "
        "Set [price] in your config file."
    )


def _with_piped(task: str, known: set[str]) -> str:
    piped = sys.stdin.read(MAX_PIPED + 1).strip()
    if len(piped) > MAX_PIPED:
        piped = piped[:MAX_PIPED] + "\n[cut: the input is longer than tupai reads]"
    piped = redact(piped, known)
    if task and piped:
        return f"{task}\n\n<stdin>\n{piped}\n</stdin>"
    return task or piped


# Other commands


def _demo(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tupai demo", description=demo.__doc__)
    parser.add_argument("--fast", action="store_true", help="skip the pauses")
    parser.add_argument("--lang", choices=sorted(LANGUAGES), help="interface language")
    options = parser.parse_args(args)
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    try:
        root = demo.make_project()
    except RuntimeError as err:
        raise ConfigError(str(err)) from None
    with demo.scripted_api(delay=0.0 if options.fast else 0.05) as api:
        config = Config(
            provider=Provider(name="scripted", base_url=api.base_url),
            model="scripted",
            mode="ask" if interactive else "edit",
            verify=demo.CHECK,
            lang=options.lang or "",
        )
        terminal = _terminal(config, sys.stdout)
        terminal.line(terminal.paint(f"{terminal.text('demo_start')}\n{root}", DIM))
        terminal.line(f"\n{terminal.paint('›', BOLD, CYAN)} {demo.TASK}\n")
        paths = Paths(root / ".tupai", root / ".tupai")
        app = App(config, root, paths, terminal, terminal.ask if interactive else None)
        code, _ = _turn(app, terminal, demo.TASK)
    shutil.rmtree(root, ignore_errors=True)
    key = PRESETS[DEFAULT_PROVIDER].key_env
    terminal.line(f"\n{terminal.text('demo_end', key=key)}")
    return code


def _doctor(args: list[str]) -> int:
    parser = _parser("doctor", "Check that your provider and model can drive tupai.")
    _provider_options(parser)
    options = parser.parse_args(args)
    config, terminal = _settings(options)

    def report(ok: bool | None, name: str, detail: str) -> None:
        mark = {True: ("✓", GREEN), False: ("✗", RED), None: ("–", YELLOW)}[ok]
        terminal.line(f"{terminal.paint(*mark)} {name:<13} {terminal.paint(visible(detail), DIM)}")

    return DONE if doctor.examine(config, Paths.find(), report) else FAILED


def _models(args: list[str]) -> int:
    parser = _parser("models", "List the models your provider serves.")
    _provider_options(parser)
    parser.add_argument("filter", nargs="?", default="", help="show only IDs containing this")
    options = parser.parse_args(args)
    config, terminal = _settings(options)
    try:
        client = ChatClient(config.provider, config.api_key)
        catalog = Catalog(client, Paths.find().state)
        catalog.load()
    except ValueError as err:
        raise ConfigError(str(err)) from None
    except ApiError as err:
        raise ConfigError(f"{err}. {advice(err, config.provider)}".strip()) from None
    found = [model for model in catalog.models() if options.filter.lower() in model.id.lower()]
    width = max((len(model.id) for model in found), default=0)
    for model in sorted(found, key=lambda model: model.id):
        facts = [f"{model.context:>9,} ctx" if model.context else " " * 13]
        if model.price:
            price = model.price
            facts.append(f"${price.input:g} in  ${price.cached:g} cached  ${price.output:g} out")
        if model.tools is False:
            facts.append("no tool calls")
        terminal.line(f"{model.id:<{width}}  {terminal.paint('  '.join(facts).rstrip(), DIM)}")
    return DONE if found else FAILED


def _sessions(args: list[str]) -> int:
    parser = _parser("sessions", "List earlier sessions, newest first.")
    parser.add_argument("--all", action="store_true", help="from every folder, not just this one")
    options = parser.parse_args(args)
    root = str(_root(options.root))
    for summary in SessionStore(Paths.find().sessions).list():
        if options.all or summary.root == root:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(summary.updated))
            where = f"  {summary.root}" if options.all else ""
            print(f"{summary.id}  {when}{where}  {visible(summary.title)[:80]}")
    return DONE


def _undo(args: list[str]) -> int:
    parser = _parser("undo", "Take back the last edits tupai made in this folder.")
    root = _root(parser.parse_args(args).root)
    session = SessionStore(Paths.find().sessions).latest(root)
    text = Text(detect(os.environ))
    terminal = Terminal(sys.stdout, text, color=_color(sys.stdout), animate=False)
    undone = Journal(session.undo_folder, root).undo()
    _report_undo(undone, terminal)
    return DONE if undone else FAILED


def _report_undo(undone: Any, terminal: Terminal) -> None:
    if undone is None:
        terminal.line(terminal.text("undo_nothing"))
        return
    if undone.restored:
        terminal.line(terminal.text("undone", files=", ".join(undone.restored)))
    if undone.skipped:
        text = terminal.text("undo_skipped", files=", ".join(undone.skipped))
        terminal.line(terminal.paint(text, YELLOW))


# Small helpers


def _settings(options: argparse.Namespace) -> tuple[Config, Terminal]:
    flags = {name: getattr(options, name) for name in ("provider", "base_url", "model")}
    config = load(_root(options.root), Paths.find(), flags, os.environ)
    return config, _terminal(config, sys.stdout)


def _terminal(config: Config, out: TextIO, *, show_text: bool = True) -> Terminal:
    return Terminal(
        out,
        Text(config.lang or detect(os.environ)),
        color=_color(out),
        animate=out.isatty() and os.environ.get("TERM") != "dumb",
        show_thinking=config.show_thinking,
        show_text=show_text,
    )


def _color(out: TextIO) -> bool:
    return out.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


def _root(path: str) -> Path:
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise ConfigError(f"{path} is not a folder")
    return root


def _load_history(paths: Paths) -> None:
    with suppress(ImportError, OSError):
        import readline

        readline.set_history_length(1_000)
        readline.read_history_file(paths.state / "history")


def _save_history(paths: Paths) -> None:
    with suppress(ImportError, OSError):
        import readline

        paths.state.mkdir(parents=True, exist_ok=True)
        readline.write_history_file(paths.state / "history")
