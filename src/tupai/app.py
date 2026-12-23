"""Wiring: one object that holds a session and everything it needs."""

from __future__ import annotations

from pathlib import Path

from .agent import Agent, Turn
from .api import ChatClient
from .catalog import Catalog
from .config import Config, Paths
from .errors import ConfigError
from .events import Event, Sink
from .journal import Journal, Undone
from .mcp import McpClient, McpError
from .policy import Ask, Gate
from .session import Session, SessionStore
from .tools import CommandTool, FileTools, Toolbox
from .workspace import Workspace


class App:
    def __init__(
        self,
        config: Config,
        root: Path,
        paths: Paths,
        emit: Sink,
        ask: Ask | None = None,
        session: Session | None = None,
    ) -> None:
        provider = config.provider
        if provider.key_env and provider.needs_key and not config.api_key:
            where = f"\nCreate one at {provider.keys_url}, then:" if provider.keys_url else ""
            raise ConfigError(
                f"no API key for {provider.name}.{where}\n  export {provider.key_env}=...\n"
                "No key yet? `tupai demo` needs none."
            )
        if not config.model:
            raise ConfigError(f"{provider.name} has no default model. Pick one with --model.")
        self.config = config
        self.root = root
        self.paths = paths
        self.emit = emit
        self.gate = Gate(config.mode, ask, config.allow)
        self.store = SessionStore(paths.sessions)
        try:
            self.client = ChatClient(provider, config.api_key)
        except ValueError as err:
            raise ConfigError(str(err)) from None
        self.catalog = Catalog(self.client, paths.state)
        self.catalog.start()
        self._servers: list[McpClient] = []
        self._extra = Toolbox()
        for name, server in config.mcp.items():
            try:
                connected = McpClient(name, server, root)
                self._servers.append(connected)
                self._extra.add(connected.tools())
            except McpError as err:
                emit(Event("notice", {"text": str(err)}))
        self.start(session)

    def start(self, session: Session | None = None) -> None:
        """Begin a session, or pick an earlier one up where it stopped."""
        self.session = session or self.store.create(self.root)
        self.journal = Journal(self.session.undo_folder, self.root)
        workspace = Workspace(self.root, self.config.protect)
        commands = CommandTool(workspace, self.config.pass_env)
        toolbox = Toolbox()
        toolbox.add(FileTools(workspace, self.journal).tools())
        toolbox.add(commands.tools())
        toolbox.add(self._extra.tools.values())
        self.agent = Agent(
            config=self.config,
            client=self.client,
            catalog=self.catalog,
            session=self.session,
            toolbox=toolbox,
            gate=self.gate,
            journal=self.journal,
            execute=commands.execute,
            emit=self.emit,
        )

    def run(self, prompt: str) -> Turn:
        return self.agent.run(prompt)

    def undo(self) -> Undone | None:
        return self.journal.undo()

    def close(self) -> None:
        for server in self._servers:
            server.close()
