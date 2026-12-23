"""Provider presets, with the request limits each one documents."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Limits:
    """Caps on one request. The agent compacts its history before it reaches them."""

    messages: int = 2_000
    tool_calls: int = 2_000
    tool_result_bytes: int = 256 * 1024
    tool_total_bytes: int = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Provider:
    name: str
    base_url: str
    key_env: str = ""
    key_file: str = ""
    needs_key: bool = True
    model: str = ""
    # Sent with a stable per-session tag, so every step can land on the same warm cache.
    conversation_header: str = ""
    # Reasoning models reject a tool conversation whose earlier reasoning went missing.
    echo_reasoning: bool = False
    # Some gateways return one tool call per reply unless they are asked for several.
    ask_parallel_calls: bool = False
    max_tokens: int = 0
    rate_card: str = ""
    keys_url: str = ""
    limits: Limits = Limits()


PRESETS: dict[str, Provider] = {
    provider.name: provider
    for provider in (
        Provider(
            name="malibu",
            base_url="https://api.malibu.tech/v1",
            key_env="MALIBU_API_KEY",
            key_file="~/.config/malibu/api_key",
            model="deepseek-v4.1-flash-1214",
            conversation_header="X-MacProvider-Conversation",
            echo_reasoning=True,
            ask_parallel_calls=True,
            max_tokens=32_768,
            rate_card="/rate-card?include_routed=1",
            keys_url="https://malibu.tech/console/keys",
            # https://malibu.tech/docs/agentic/tool-calling
            limits=Limits(messages=256, tool_calls=128, tool_total_bytes=1024 * 1024),
        ),
        Provider(
            name="deepseek",
            base_url="https://api.deepseek.com",
            key_env="DEEPSEEK_API_KEY",
            model="deepseek-flash",
            echo_reasoning=True,
            keys_url="https://platform.deepseek.com",
        ),
        Provider(
            name="openrouter",
            base_url="https://openrouter.ai/api/v1",
            key_env="OPENROUTER_API_KEY",
            keys_url="https://openrouter.ai/keys",
        ),
        Provider(name="ollama", base_url="http://localhost:11434/v1"),
    )
}

DEFAULT_PROVIDER = "malibu"
