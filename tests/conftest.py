from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tupai.app import App
from tupai.config import Config, Paths
from tupai.events import Event
from tupai.providers import PRESETS, Limits, Provider
from tupai.scripted import Script, ScriptedApi, Step


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """No test may read the developer's own settings, keys or sessions."""
    monkeypatch.setenv("TUPAI_HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("user")))
    for name in ("TUPAI_MODEL", "TUPAI_PROVIDER", "TUPAI_API_KEY", "MALIBU_API_KEY", "NO_COLOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "en_US.UTF-8")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text("def greet(name):\n    return 'hi ' + name\n")
    (root / "notes.txt").write_text("one\ntwo\nthree\n")
    return root.resolve()


class Harness:
    """An App talking to a scripted API, with every event recorded."""

    def __init__(self, app: App, api: ScriptedApi, events: list[Event]) -> None:
        self.app = app
        self.api = api
        self.events = events

    def run(self, prompt: str = "do it") -> Any:
        return self.app.run(prompt)

    def kinds(self) -> list[str]:
        return [event.kind for event in self.events]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [event.data for event in self.events if event.kind == kind]

    def results(self) -> list[str]:
        """What the model was told by each tool call, in order."""
        return [m["content"] for m in self.app.session.messages if m["role"] == "tool"]


Start = Callable[..., Harness]


@pytest.fixture
def start(project: Path) -> Iterator[Start]:
    """start(steps, **config) -> Harness. The mode is auto unless the test says otherwise."""
    apis: list[ScriptedApi] = []

    def build(
        script: Script | list[Step],
        *,
        ask: Any = None,
        session: Any = None,
        limits: Limits | None = None,
        **settings: Any,
    ) -> Harness:
        api = ScriptedApi(script)
        api.__enter__()
        apis.append(api)
        provider = Provider(
            name="scripted",
            base_url=api.base_url,
            conversation_header="X-Conversation",
            echo_reasoning=True,
            limits=limits or Limits(),
        )
        events: list[Event] = []
        config = Config(provider=provider, model="scripted", **{"mode": "auto", **settings})
        app = App(config, project, Paths.find(), events.append, ask, session)
        app.client._sleep = lambda seconds: None
        return Harness(app, api, events)

    yield build
    for api in apis:
        api.__exit__()


@pytest.fixture
def malibu() -> Callable[[ScriptedApi], Provider]:
    """The real Malibu preset, pointed at a local server."""
    return lambda api: replace(PRESETS["malibu"], base_url=api.base_url)
