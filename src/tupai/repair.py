"""Reading tool calls the way fast models actually write them.

Syntax slips are repaired: code fences, trailing commas, raw newlines in strings, Python
literals. Content is never made up. Arguments that were cut off stay an error, because closing
the brackets by hand would turn half a file into a finished-looking one.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Collection
from typing import Any

from .api import ToolCall
from .errors import ToolError

_STRING = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"', re.DOTALL)
_STRING_OR_COMMA = re.compile(_STRING.pattern + r"|,(?=\s*[}\]])", re.DOTALL)
_FENCE = re.compile(r"^```[\w-]*\s*\n(.*?)\n?```$", re.DOTALL)
_HERMES = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
# DeepSeek writes its own markup when a gateway fails to parse a call. V4 and V4.1 differ in
# the block name and in a space after the marker.
_BAR = r"[|\uff5c]"
_DSML = rf"{_BAR}DSML{_BAR}\s*"
_DSML_BLOCK = re.compile(rf"<{_DSML}(tool_calls|function_calls|calls)>(.*?)</{_DSML}\1>", re.DOTALL)
_DSML_CALL = re.compile(rf'<{_DSML}invoke name="([^"]+)">(.*?)</{_DSML}invoke>', re.DOTALL)
_DSML_ARG = re.compile(
    rf'<{_DSML}parameter name="([^"]+)"(?: string="(true|false)")?>(.*?)</{_DSML}parameter>',
    re.DOTALL,
)


def parse_arguments(raw: str) -> dict[str, Any]:
    """The arguments of a tool call as a dict, or ToolError if they cannot be read."""
    text = raw.strip()
    if not text:
        return {}
    if fenced := _FENCE.match(text):
        text = fenced[1].strip()
    for candidate in (text, _drop_trailing_commas(text)):
        try:
            value = json.loads(candidate, strict=False)
        except ValueError:
            continue
        if isinstance(value, str):
            return parse_arguments(value)  # encoded twice
        if isinstance(value, dict):
            return value
        break
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        value = None
    if isinstance(value, dict):
        return {str(key): item for key, item in value.items()}
    if text.startswith("{") and not _is_closed(text):
        raise ToolError(
            "the arguments were cut off before the JSON ended, so nothing was run. "
            "Send them again, in smaller pieces if they are long."
        )
    raise ToolError("the arguments are not a JSON object. Send them again as valid JSON.")


def _drop_trailing_commas(text: str) -> str:
    return _STRING_OR_COMMA.sub(lambda found: "" if found[0] == "," else found[0], text)


def _is_closed(text: str) -> bool:
    bare = _STRING.sub("", text)
    opened = bare.count("{") + bare.count("[")
    return '"' not in bare and opened <= bare.count("}") + bare.count("]")


def leaked_calls(text: str, tools: Collection[str]) -> tuple[str, list[ToolCall]]:
    """Tool calls written into the reply as text, and the reply without them.

    Only a block that ends the reply and names real tools counts. Anything else is the model
    talking about markup, not using it.
    """
    calls: list[ToolCall] = []
    start, end = len(text), 0
    for block in _DSML_BLOCK.finditer(text):
        start = min(start, block.start())
        for name, body in _DSML_CALL.findall(block[2]):
            arguments = {
                key: value if string != "false" else _json_or_text(value)
                for key, string, value in _DSML_ARG.findall(body)
            }
            calls.append(ToolCall(name=name, arguments=json.dumps(arguments, ensure_ascii=False)))
        end = block.end()
    if not calls:
        for block in _HERMES.finditer(text):
            try:
                value = parse_arguments(block[1])
            except ToolError:
                return text, []
            start = min(start, block.start())
            arguments = value.get("arguments", value.get("parameters", {}))
            encoded = arguments if isinstance(arguments, str) else json.dumps(arguments)
            calls.append(ToolCall(name=str(value.get("name", "")), arguments=encoded))
            end = block.end()
    if not calls or text[end:].strip() or any(call.name not in tools for call in calls):
        return text, []
    return text[:start].rstrip(), calls


def _json_or_text(value: str) -> Any:
    try:
        return json.loads(value)
    except ValueError:
        return value
