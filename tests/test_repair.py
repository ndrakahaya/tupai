from __future__ import annotations

import json

import pytest

from tupai.errors import ToolError
from tupai.repair import leaked_calls, parse_arguments

BAR = "\uff5c"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", {}),
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('{"a": [1, 2,], "b": "x,}",}', {"a": [1, 2], "b": "x,}"}),
        ('{"code": "line one\nline two"}', {"code": "line one\nline two"}),
        ('"{\\"a\\": 1}"', {"a": 1}),
        ("{'a': 'it', 'b': True, 'c': None}", {"a": "it", "b": True, "c": None}),
        (r'{"a": "say \"hi\", }"}', {"a": 'say "hi", }'}),
    ],
)
def test_syntax_slips_are_repaired(raw: str, expected: dict[str, object]):
    assert parse_arguments(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ['{"path": "a.py", "content": "def f():\\n    ret', '{"path": "a.py"', '{"a": [1, 2'],
)
def test_cut_off_arguments_are_never_completed(raw: str):
    with pytest.raises(ToolError, match="cut off"):
        parse_arguments(raw)


@pytest.mark.parametrize("raw", ["[1, 2]", "42", "read the file", '{"a" 1}'])
def test_anything_else_is_an_error(raw: str):
    with pytest.raises(ToolError, match="valid JSON"):
        parse_arguments(raw)


def test_hermes_markup_is_a_call():
    call = '{"name": "read_file", "arguments": {"path": "a"}}'
    text = f"Reading it.\n<tool_call>\n{call}\n</tool_call>"
    rest, calls = leaked_calls(text, {"read_file"})
    assert rest == "Reading it."
    assert [(c.name, json.loads(c.arguments)) for c in calls] == [("read_file", {"path": "a"})]


@pytest.mark.parametrize(
    ("block", "gap", "bar"),
    [("tool_calls", "", BAR), ("calls", " ", BAR), ("tool_calls", "", "|")],
    ids=["v4", "v4.1", "ascii"],
)
def test_deepseek_markup_is_a_call(block: str, gap: str, bar: str):
    tag = f"{bar}DSML{bar}{gap}"
    text = (
        f"<{tag}{block}>\n"
        f'<{tag}invoke name="read_file">\n'
        f'<{tag}parameter name="path" string="true">a <b>.py</{tag}parameter>\n'
        f'<{tag}parameter name="limit" string="false">20</{tag}parameter>\n'
        f"</{tag}invoke>\n"
        f'<{tag}invoke name="list_files">\n</{tag}invoke>\n'
        f"</{tag}{block}>"
    )
    rest, calls = leaked_calls(text, {"read_file", "list_files"})
    assert rest == ""
    assert [(c.name, json.loads(c.arguments)) for c in calls] == [
        ("read_file", {"path": "a <b>.py", "limit": 20}),
        ("list_files", {}),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "No markup here.",
        '<tool_call>{"name": "unknown", "arguments": {}}</tool_call>',
        '<tool_call>{"name": "read_file", "arguments": {}}</tool_call> is how a call looks.',
        '<tool_call>{"name": "read_file", "argum',
        "<tool_call>{broken}</tool_call>",
    ],
)
def test_talking_about_markup_is_not_a_call(text: str):
    assert leaked_calls(text, {"read_file"}) == (text, [])
