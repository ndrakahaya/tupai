"""Settings, from the least to the most specific: defaults, user file, environment, flags.

A project's own `.tupai.toml` is read too, but it comes with the code, and the code may come
from a stranger. So it can only make tupai stricter, or suggest a verify command that the
person has to approve once. It can never choose the provider, the mode, or what runs unasked.
"""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .catalog import Price
from .errors import ConfigError
from .journal import write_atomic
from .policy import MODES
from .providers import DEFAULT_PROVIDER, PRESETS, Provider

PROJECT_FILE = ".tupai.toml"
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")

_USER_KEYS: dict[str, type | tuple[type, ...]] = {
    "provider": str,
    "model": str,
    "mode": str,
    "effort": str,
    "verify": str,
    "lang": str,
    "max_tokens": int,
    "max_steps": int,
    "max_cost": (int, float),
    "context": int,
    "show_thinking": bool,
    "allow": list,
    "protect": list,
    "pass_env": list,
    "price": dict,
    "providers": dict,
    "mcp": dict,
}
_PROJECT_KEYS: dict[str, type | tuple[type, ...]] = {"verify": str, "protect": list}


@dataclass(frozen=True, slots=True)
class Paths:
    config: Path
    state: Path

    @classmethod
    def find(cls, env: Mapping[str, str] = os.environ) -> Paths:
        if home := env.get("TUPAI_HOME"):
            return cls(Path(home), Path(home) / "state")
        config = Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        state = Path(env.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        return cls(config / "tupai", state / "tupai")

    @property
    def settings(self) -> Path:
        return self.config / "config.toml"

    @property
    def sessions(self) -> Path:
        return self.state / "sessions"


@dataclass(frozen=True, slots=True)
class McpServer:
    command: tuple[str, ...]
    env: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Config:
    provider: Provider
    model: str
    api_key: str = ""
    mode: str = "ask"
    effort: str = ""
    verify: str = ""
    lang: str = ""
    max_tokens: int = 0
    max_steps: int = 100
    max_cost: float = 0.0
    context: int = 0
    show_thinking: bool = False
    allow: tuple[str, ...] = ()
    protect: tuple[str, ...] = ()
    pass_env: tuple[str, ...] = ()
    price: Price | None = None
    mcp: dict[str, McpServer] = field(default_factory=dict)
    suggested_verify: str = ""  # from the project file, not approved yet


def load(root: Path, paths: Paths, flags: Mapping[str, Any], env: Mapping[str, str]) -> Config:
    user = _read(paths.settings, _USER_KEYS)
    project = _read(root / PROJECT_FILE, _PROJECT_KEYS)
    named = {
        "provider": env.get("TUPAI_PROVIDER"),
        "model": env.get("TUPAI_MODEL"),
    }
    settings = {**user, **_given(named), **_given(flags)}
    provider = _provider(settings, user.get("providers", {}))
    # A model named in the file belongs to the provider named there, not to one from a flag.
    moved = provider.name != user.get("provider", DEFAULT_PROVIDER)
    if moved and not (named["model"] or flags.get("model")):
        settings.pop("model", None)

    config = Config(
        provider=provider,
        model=settings.get("model") or provider.model,
        api_key=_api_key(provider, env),
        verify=settings.get("verify", ""),
        max_tokens=settings.get("max_tokens", 0),
        protect=(*_strings(user, "protect"), *_strings(project, "protect")),
        price=_price(user.get("price")),
        mcp={name: _mcp(name, value) for name, value in user.get("mcp", {}).items()},
        allow=_strings(user, "allow"),
        pass_env=_strings(user, "pass_env"),
    )
    for key in ("mode", "effort", "lang", "max_steps", "max_cost", "context", "show_thinking"):
        if key in settings:
            setattr(config, key, settings[key])
    if config.mode not in MODES:
        raise ConfigError(f"mode must be one of {', '.join(MODES)}, not {config.mode!r}")
    if config.effort and config.effort not in EFFORTS:
        raise ConfigError(f"effort must be one of {', '.join(EFFORTS)}, not {config.effort!r}")
    if suggested := project.get("verify", ""):
        if config.verify or is_trusted(paths, root, suggested):
            config.verify = config.verify or suggested
        else:
            config.suggested_verify = suggested
    return config


def is_trusted(paths: Paths, root: Path, command: str) -> bool:
    return _trusted(paths).get(str(root)) == _digest(command)


def trust(paths: Paths, root: Path, command: str) -> None:
    """Remember that this exact command may run in this exact folder."""
    known = {**_trusted(paths), str(root): _digest(command)}
    write_atomic(paths.state / "trust.json", json.dumps(known, indent=2).encode(), mode=0o600)


def _trusted(paths: Paths) -> dict[str, str]:
    try:
        known = json.loads((paths.state / "trust.json").read_bytes())
    except (OSError, ValueError):
        return {}
    return known if isinstance(known, dict) else {}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _read(path: Path, keys: Mapping[str, type | tuple[type, ...]]) -> dict[str, Any]:
    try:
        settings = tomllib.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as err:
        raise ConfigError(f"{path}: {err}") from None
    for key, value in settings.items():
        if key not in keys:
            raise ConfigError(f"{path}: unknown setting {key!r}. Known: {', '.join(keys)}")
        if not isinstance(value, keys[key]) or (keys[key] is int and isinstance(value, bool)):
            raise ConfigError(f"{path}: {key} has the wrong type")
    return settings


def _given(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value not in (None, "")}


def _provider(settings: Mapping[str, Any], custom: Mapping[str, Any]) -> Provider:
    if url := settings.get("base_url"):
        return Provider(name="custom", base_url=url, key_env="TUPAI_API_KEY", needs_key=False)
    name = settings.get("provider", DEFAULT_PROVIDER)
    if name in custom:
        known = {"base_url", "key_env", "model", "conversation_header", "echo_reasoning"}
        extra = set(custom[name]) - known
        if extra or "base_url" not in custom[name]:
            wrong = f"unknown {', '.join(sorted(extra))}" if extra else "base_url is missing"
            raise ConfigError(f"providers.{name}: {wrong}")
        base = PRESETS.get(name, Provider(name=name, base_url=""))
        return replace(base, **custom[name])
    if name not in PRESETS:
        raise ConfigError(f"unknown provider {name!r}. Known: {', '.join([*PRESETS, *custom])}")
    return PRESETS[name]


def _api_key(provider: Provider, env: Mapping[str, str]) -> str:
    if provider.key_env and env.get(provider.key_env):
        return env[provider.key_env].strip()
    if provider.key_file:
        try:
            return Path(provider.key_file).expanduser().read_text("utf-8").strip()
        except OSError:
            return ""
    return ""


def _strings(settings: Mapping[str, Any], key: str) -> tuple[str, ...]:
    values = settings.get(key, [])
    if not all(isinstance(value, str) for value in values):
        raise ConfigError(f"{key} must be a list of strings")
    return tuple(values)


def _price(raw: Any) -> Price | None:
    if raw is None:
        return None
    try:
        return Price(float(raw["input"]), float(raw["cached"]), float(raw["output"]))
    except (KeyError, TypeError, ValueError):
        raise ConfigError("price needs input, cached and output, in dollars per million") from None


def _mcp(name: str, raw: Any) -> McpServer:
    command = raw.get("command") if isinstance(raw, dict) else None
    if not command or not isinstance(command, list) or not all(isinstance(c, str) for c in command):
        raise ConfigError(f'mcp.{name}: command must be a list, such as ["npx", "-y", "server"]')
    env = {str(key): str(value) for key, value in raw.get("env", {}).items()}
    return McpServer(tuple(command), env)
