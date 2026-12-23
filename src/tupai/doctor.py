"""`tupai doctor`: find out in a minute whether a provider can drive the agent."""

from __future__ import annotations

import shutil
import sys
import time
from collections.abc import Callable

from .api import ApiError, ChatClient, Reply, advice
from .catalog import Catalog
from .config import Config, Paths

Report = Callable[[bool | None, str, str], None]

_TOOL = {
    "type": "function",
    "function": {
        "name": "add",
        "description": "Add two integers.",
        "parameters": {
            "type": "object",
            "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
            "required": ["a", "b"],
        },
    },
}
# Long enough to fill a few cache blocks, so the second request can show a cache hit.
_PADDING = "Rules: be brief, use the tool for arithmetic, and never guess a sum. " * 60


def examine(config: Config, paths: Paths, report: Report) -> bool:
    """Check the setup, then make two small paid requests. True if everything works."""
    provider = config.provider
    version = ".".join(map(str, sys.version_info[:3]))
    report(True, "Python", version)
    report(shutil.which("git") is not None or None, "git", "optional, for listing files")

    if provider.key_env and provider.needs_key and not config.api_key:
        hint = f" (create one at {provider.keys_url})" if provider.keys_url else ""
        report(False, "API key", f"${provider.key_env} is not set{hint}")
        return False
    if not config.model:
        report(False, "Model", "none chosen; pass --model")
        return False
    report(True, "API key", f"found for {provider.name}" if config.api_key else "none, none needed")

    try:
        client = ChatClient(provider, config.api_key, retries=1)
    except ValueError as err:
        report(False, "Address", str(err))
        return False
    catalog = Catalog(client, paths.state)
    try:
        catalog.load()
        listed = {model.id for model in catalog.models()}
        model = catalog.find(config.model)
        if listed and model.id not in listed:
            report(False, "Model", f"{provider.name} does not list {config.model}")
            return False
        about = [config.model]
        if model.context:
            about.append(f"{model.context:,} tokens of context")
        if model.price:
            price = model.price
            about.append(f"${price.input:g} in, ${price.cached:g} cached, ${price.output:g} out")
        report(True, "Model", " · ".join(about))
    except (ApiError, OSError) as err:
        report(None, "Model list", f"not available ({err})")

    return _round_trip(client, config, report)


def _round_trip(client: ChatClient, config: Config, report: Report) -> bool:
    messages = [
        {"role": "system", "content": _PADDING},
        {"role": "user", "content": "What is 1234 + 4321? Use the tool, then state the result."},
    ]
    echo = client.provider.echo_reasoning
    tag = f"tupai-doctor-{time.time_ns()}"

    def ask() -> tuple[Reply, float]:
        """One reply, and how long its first token took."""
        sent = time.monotonic()
        arrived: list[float] = []
        reply = client.stream(
            {"model": config.model, "messages": messages, "tools": [_TOOL]},
            conversation=tag,
            on_delta=lambda kind, text: arrived.append(time.monotonic()),
            on_retry=lambda err, wait: report(None, "Busy", f"{err}; trying again in {wait:.0f}s"),
        )
        return reply, (arrived[0] if arrived else time.monotonic()) - sent

    try:
        reply, waited = ask()
        report(True, "Streaming", f"first token after {waited:.1f}s")
        if not reply.tool_calls:
            report(False, "Tool calls", "the model answered without calling the tool")
            return False
        call = reply.tool_calls[0]
        report(True, "Tool calls", f"{call.name}({call.arguments})")
        messages.append(reply.to_message(echo_reasoning=echo))
        messages.append({"role": "tool", "tool_call_id": call.id, "content": "5555"})
        reply, waited = ask()
    except ApiError as err:
        hint = advice(err, client.provider)
        report(False, "Request", f"{err}{f' {hint}' if hint else ''}")
        return False
    said = "5555" in reply.content.replace(",", "").replace(".", "")
    detail = f"read back correctly, first token after {waited:.1f}s"
    report(said, "Tool results", detail if said else f"answered {reply.content!r}")
    cached = reply.usage.cached
    share = f"{cached} of {reply.usage.prompt} prompt tokens on the second request"
    report(True if cached else None, "Prompt cache", share if cached else "no hit reported")
    return said
