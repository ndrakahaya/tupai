from __future__ import annotations

import itertools
import json
import random
from pathlib import Path
from typing import Any

import pytest

from tupai.api import ApiError
from tupai.catalog import Price
from tupai.context import over_limits, system_prompt
from tupai.policy import Decision
from tupai.providers import PRESETS, Limits
from tupai.scripted import Step

FIX = ("edit_file", {"path": "app.py", "old": "'hi '", "new": "'hello '"})


def read(path: str = "app.py", **more: Any) -> tuple[str, dict[str, Any]]:
    return "read_file", {"path": path, **more}


def assert_append_only(requests: list[dict[str, Any]]) -> None:
    """Every request must start with the exact bytes of the one before it."""
    for earlier, later in itertools.pairwise(requests):
        assert later["tools"] == earlier["tools"]
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
        assert {k: v for k, v in later.items() if k != "messages"} == {
            k: v for k, v in earlier.items() if k != "messages"
        }


def assert_well_formed(messages: list[dict[str, Any]]) -> None:
    """What every provider insists on: each call answered once, right after it was made."""
    open_calls: list[str] = []
    for message in messages:
        if message["role"] == "tool":
            assert message["tool_call_id"] == open_calls.pop(0)
            assert isinstance(message["content"], str)
        else:
            assert not open_calls
        for call in message.get("tool_calls") or ():
            assert isinstance(json.loads(call["function"]["arguments"]), dict)
            open_calls.append(call["id"])
    assert not open_calls


def test_a_whole_task(start, project: Path):
    check = """python3 -c 'import app; print(app.greet("x"))'"""
    h = start(
        [
            Step(thinking="Look first.", calls=[read(), ("search", {"pattern": "hi"})]),
            Step(text="Changing the greeting.", calls=[FIX]),
            Step(calls=[("run_command", {"command": check})]),
            Step(text="Done."),
        ]
    )
    turn = h.run("Say hello instead of hi")
    assert (turn.status, turn.text, turn.steps, turn.changed) == ("done", "Done.", 4, ["app.py"])
    assert "'hello ' + name" in (project / "app.py").read_text()
    assert h.results()[-1] == "hello x\n[exit code 0]"
    assert turn.usage.prompt > turn.usage.cached > 0
    assert_append_only(h.api.requests)
    assert_well_formed(h.app.session.messages)


def test_reasoning_goes_back_with_every_request(start):
    h = start([Step(thinking="hmm", calls=[read()]), Step(calls=[read("notes.txt")]), Step("ok")])
    h.run()
    replies = [m for m in h.api.requests[-1]["messages"] if m["role"] == "assistant"]
    assert [m["reasoning_content"] for m in replies] == ["hmm", ""]


def test_a_session_keeps_one_conversation_tag(start):
    h = start([Step("one"), Step("two")])
    h.run()
    h.run()
    tags = {headers["x-conversation"] for headers in h.api.headers}
    assert tags == {f"tupai-{h.app.session.id}"}


def test_the_prefix_survives_turns_and_resuming(start, project: Path):
    first = start([Step(calls=[read()]), Step("one"), Step("two")])
    first.run("a")
    first.run("b")
    (project / "AGENTS.md").write_text("New rules that arrived mid-session.")
    session = first.app.store.open(first.app.session.id)
    second = start([Step("three")], session=session)
    second.run("c")
    assert_append_only([*first.api.requests, *second.api.requests])


def test_failed_checks_go_back_to_the_model(start, project: Path):
    wrong = ("edit_file", {"path": "app.py", "old": "'hi '", "new": "'hey '"})
    right = ("edit_file", {"path": "app.py", "old": "'hey '", "new": "'hello '"})
    h = start(
        [Step(calls=[wrong]), Step("Done."), Step(calls=[right]), Step("Really done.")],
        verify="grep hello app.py",
    )
    turn = h.run()
    assert (turn.status, turn.verified, turn.text) == ("done", True, "Really done.")
    assert [event["ok"] for event in h.of("verified")] == [False, True]
    told = h.api.requests[2]["messages"][-1]
    assert told["role"] == "user"
    assert "`grep hello app.py` failed with exit code 1" in told["content"]
    assert_append_only(h.api.requests)


def test_a_check_that_never_passes_ends_the_turn(start):
    steps = []
    for n in range(4):
        edit = {"path": "notes.txt", "old": f"one{'!' * n}\n", "new": f"one{'!' * (n + 1)}\n"}
        steps += [Step(calls=[("edit_file", edit)]), Step("Done.")]
    turn = start(steps, verify="false").run()
    assert (turn.status, turn.verified, turn.steps) == ("unverified", False, 8)


def test_no_check_without_edits_or_after_the_model_ran_it(start):
    h = start([Step(calls=[read()]), Step("Nothing to do.")], verify="false")
    assert h.run().verified is None
    check = ("run_command", {"command": "true"})
    h = start([Step(calls=[FIX]), Step(calls=[check]), Step("Done.")], verify="true")
    h.run()
    assert h.of("verify") == []


def test_undo_takes_back_a_whole_turn(start, project: Path):
    before = (project / "app.py").read_text()
    new = ("write_file", {"path": "extra.py", "content": "x = 1\n"})
    h = start([Step(calls=[FIX, new]), Step("Done.")])
    h.run()
    h.app.undo()
    assert (project / "app.py").read_text() == before
    assert not (project / "extra.py").exists()


def test_denied_actions_change_nothing_and_tell_the_model_why(start, project: Path):
    before = (project / "app.py").read_text()
    h = start(
        [Step(calls=[FIX]), Step("All right.")],
        mode="ask",
        ask=lambda request, risk: Decision(False, "The user said no, and wrote: use hey"),
    )
    h.run()
    assert (project / "app.py").read_text() == before
    assert h.results() == ["Not run. The user said no, and wrote: use hey"]


def test_unattended_runs_cannot_approve_themselves(start, project: Path):
    h = start([Step(calls=[("run_command", {"command": "touch x"})]), Step("ok")], mode="edit")
    h.run()
    assert "nobody is here" in h.results()[0]
    assert not (project / "x").exists()


def test_bad_calls_come_back_as_errors(start):
    h = start(
        [
            Step(calls=[("read_file", '{"path": "app'), ("nope", {}), read("gone.py")]),
            Step(calls=[("read_file", '{"path": "app.py",}')]),
            Step("ok"),
        ]
    )
    assert h.run().ok
    cut, unknown, missing, repaired = h.results()
    assert "cut off" in cut
    assert "no tool called" in unknown
    assert "does not exist" in missing
    assert repaired.startswith("1\tdef greet")
    assert_well_formed(h.app.session.messages)


def test_calls_leaked_into_text_still_run(start):
    text = 'Sure.\n<tool_call>{"name": "read_file", "arguments": {"path": "app.py"}}</tool_call>'
    h = start([Step(text), Step("ok")])
    h.run()
    assert h.results()[0].startswith("1\tdef greet")
    assert h.app.session.messages[2]["content"] == "Sure."
    assert_well_formed(h.app.session.messages)


def test_repeated_ids_are_made_unique(start, monkeypatch: pytest.MonkeyPatch):
    h = start([Step(calls=[read()]), Step(calls=[read("notes.txt")]), Step("ok")])
    monkeypatch.setattr(h.api, "call_id", lambda: "call_0")
    h.run()
    ids = [m["tool_call_id"] for m in h.app.session.messages if m["role"] == "tool"]
    assert len(set(ids)) == 2
    assert_well_formed(h.app.session.messages)


def test_going_in_circles_is_noticed_then_stopped(start):
    h = start([Step(calls=[read()])] * 20)
    turn = h.run()
    assert (turn.status, turn.steps) == ("loop", 6)
    assert "same result 3 times" in h.results()[2]
    assert_well_formed(h.app.session.messages)


def test_failing_the_same_way_after_new_edits_is_not_a_circle(start):
    steps = []
    for n in range(8):
        edit = {"path": "notes.txt", "old": f"one{'!' * n}\n", "new": f"one{'!' * (n + 1)}\n"}
        steps += [
            Step(calls=[("edit_file", edit)]),
            Step(calls=[("run_command", {"command": "false"})]),
        ]
    h = start([*steps, Step("I am stuck.")])
    assert h.run().text == "I am stuck."
    assert "same result" not in "".join(h.results())


def test_an_empty_reply_gets_a_nudge(start):
    h = start([Step(thinking="Hmm."), Step(calls=[read()]), Step("Here it is.")])
    assert h.run().text == "Here it is."
    assert "empty" in h.api.requests[1]["messages"][-1]["content"]
    assert start([Step(thinking="Hmm.")] * 9).run().steps == 3


def test_limits_on_steps_and_cost(start):
    steps = [Step(calls=[read("notes.txt", limit=n)]) for n in range(1, 30)]
    assert (lambda t: (t.status, t.steps))(start(steps, max_steps=4).run()) == ("limit", 4)
    price = Price(input=1_000.0, cached=1_000.0, output=1_000.0)
    turn = start(steps, price=price, max_cost=0.5).run()
    assert turn.status == "limit"
    assert turn.cost is not None
    assert 0.5 <= turn.cost < 5


def test_a_reply_cut_at_the_output_limit_continues(start):
    h = start([Step("The first half", finish="length"), Step("and the second.")])
    assert h.run().text == "and the second."
    assert "cut off" in h.api.requests[1]["messages"][-1]["content"]


def test_secrets_in_output_never_reach_the_provider(start, project: Path):
    secret = "sk-" + "a1B2c3D4" * 5
    (project / "conf.py").write_text(f"KEY = '{secret}'\nDEBUG = 1\n")
    near_miss = ("edit_file", {"path": "conf.py", "old": f"KEY = '{secret[:-1]}'", "new": "x"})
    (project / "AGENTS.md").write_text(f"The staging key is {secret}.")
    looks = [read("conf.py"), ("search", {"pattern": "KEY"}), near_miss]
    h = start([Step(calls=looks), Step("ok")])
    h.run()
    assert "closest text" in h.results()[2]
    sent = json.dumps(h.api.requests).replace(json.dumps(near_miss[1])[1:-1], "")
    assert secret not in sent
    assert "[redacted by tupai]" in h.results()[0]
    assert "DEBUG = 1" in h.results()[0]


def test_dotenv_values_never_reach_the_model_even_through_a_shell_command(start, project: Path):
    (project / ".env").write_text("MAIL_PASSWORD=maple-77-lantern\nHOST=localhost\n")
    (project / "app.py").write_text("import os\nHOST = 'localhost'\n")
    sneaky = """python3 -c "print(open('.e' + 'nv').read())" """
    looks = [("run_command", {"command": sneaky}), read("app.py")]
    h = start(
        [
            Step(calls=looks),
            Step("Read it."),
            Step(calls=[("run_command", {"command": sneaky})]),
            Step("ok"),
        ]
    )
    h.run()
    assert "maple-77-lantern" not in json.dumps(h.api.requests)
    assert "MAIL_PASSWORD=[redacted by tupai]" in h.results()[0]
    assert "HOST = 'localhost'" in h.results()[1], "a plain setting was blanked"

    (project / ".env").write_text("MAIL_PASSWORD=birch-12-meadow\n")
    h.run("again")
    assert "birch-12-meadow" not in json.dumps(h.api.requests), "a changed .env was not picked up"


def test_interrupting_keeps_the_history_usable(start, monkeypatch: pytest.MonkeyPatch):
    h = start([Step(calls=[read(), read("notes.txt")]), Step("Welcome back.")])
    prepare = h.app.agent.toolbox.prepare

    def interrupt(name: str, arguments: dict[str, Any]) -> Any:
        if arguments["path"] == "notes.txt":
            raise KeyboardInterrupt
        return prepare(name, arguments)

    monkeypatch.setattr(h.app.agent.toolbox, "prepare", interrupt)
    assert h.run().status == "interrupted"
    assert h.results()[1] == "Interrupted by the user."
    assert_well_formed(h.app.session.messages)
    assert h.run("go on").text == "Welcome back."


def test_a_killed_session_is_repaired_on_resume(start):
    h = start([Step(calls=[read()]), Step("ok")])
    h.run()
    session = h.app.session
    session.messages[:] = session.messages[:3]  # as if tupai died before running the call
    resumed = start([Step("Back.")], session=session)
    assert resumed.run("go on").text == "Back."
    assert_well_formed(resumed.api.requests[0]["messages"])


def test_provider_errors_surface_and_leave_a_usable_session(start):
    h = start([Step(status=401, error={"message": "bad key"}), Step("ok")])
    with pytest.raises(ApiError, match="bad key"):
        h.run()
    assert h.run("again").text == "ok"


# Compaction


def busy(count: int) -> list[Step]:
    """Steps that each make one different call."""
    return [Step(calls=[read("notes.txt", limit=n)]) for n in range(1, count + 1)]


def test_compacts_before_a_provider_cap_is_hit(start):
    limits = Limits(messages=60, tool_calls=30)

    def script(request: dict[str, Any]) -> Step:
        messages = request["messages"]
        calls = sum(len(m.get("tool_calls") or ()) for m in messages)
        assert len(messages) <= limits.messages, "the provider would refuse this request"
        assert calls <= limits.tool_calls, "the provider would refuse this request"
        assert_well_formed(messages)
        if "about to be compacted" in str(messages[-1]["content"]):
            return Step("Read notes.txt many times. Still to do: read it more.")
        return next(steps)

    steps = iter([*busy(70), Step("Finished.")])
    h = start(script, limits=limits)
    turn = h.run("Read the notes 70 times")
    assert turn.text == "Finished."
    assert len(h.of("compact")) >= 2
    carried = h.api.requests[-1]["messages"][1]["content"]
    assert "Still to do: read it more." in carried
    assert carried.endswith("Carry on with the current task from here.")


def test_a_long_chat_without_tools_stays_under_the_message_cap(start):
    def script(request: dict[str, Any]) -> Step:
        assert len(request["messages"]) <= 30, "the provider would refuse this request"
        return Step("Noted.")

    h = start(script, limits=Limits(messages=30))
    for number in range(40):
        assert h.run(f"fact {number}").text == "Noted."
    assert h.of("compact")


def test_malibu_caps_leave_room_for_a_busy_step():
    limits = PRESETS["malibu"].limits
    call = {"id": "x", "function": {"name": "read_file", "arguments": "{}"}}
    history: list[dict[str, Any]] = [{"role": "system", "content": ""}]
    while not over_limits(history, limits):
        history.append({"role": "assistant", "content": None, "tool_calls": [call]})
        history.append({"role": "tool", "tool_call_id": "x", "content": "ok"})
    calls = sum(len(m.get("tool_calls") or ()) for m in history)
    assert limits.tool_calls - calls >= 8
    assert limits.messages - len(history) >= 12


def test_compacts_when_the_window_fills_up(start, project: Path):
    (project / "big.txt").write_text(("word " * 20 + "\n") * 400)
    h = start([Step(calls=[read("big.txt")]), Step("Summary."), Step("Done.")], context=4_000)
    turn = h.run("Read the big file")
    assert turn.text == "Done."
    compacted = h.api.requests[-1]["messages"]
    assert [m["role"] for m in compacted] == ["system", "user"]
    assert "Read the big file" in compacted[1]["content"]
    assert "Summary." in compacted[1]["content"]


def test_the_summary_request_reads_the_history_from_cache(start):
    h = start([Step(calls=[read()]), Step("one"), Step("The summary."), Step("two")])
    h.run("a")
    h.app.agent.compact()
    asked = h.api.requests[2]
    assert asked["messages"][: len(h.api.requests[1]["messages"])] == h.api.requests[1]["messages"]
    assert asked["tools"] == h.api.requests[1]["tools"]
    h.run("b")
    final = h.api.requests[3]["messages"]
    assert final[0] == h.api.requests[0]["messages"][0]
    assert "The summary." in final[1]["content"]
    assert final[2] == {"role": "user", "content": "b"}


def test_a_new_request_is_never_summarized_away(start):
    long_request = "Rename these: " + " ".join(f"name_{n}" for n in range(4_000))
    h = start([Step("one"), Step("The summary."), Step("Renamed.")], context=6_000)
    h.run("hello")
    h.run(long_request)
    assert long_request in h.api.requests[-1]["messages"][-1]["content"]


def test_a_failed_summary_still_carries_the_essentials(start):
    fail = Step(status=400, error={"message": "no"})
    h = start([Step(calls=[FIX]), Step("one"), fail, Step("two")])
    h.run("Say hello")
    h.app.agent.compact()
    h.run("b")
    carried = h.api.requests[-1]["messages"][1]["content"]
    assert "Say hello" in carried
    assert "app.py" in carried


def test_a_request_the_provider_calls_too_long_is_compacted_and_sent_again(start):
    too_long = Step(status=400, error={"message": "x", "code": "context_length_exceeded"})
    h = start([Step(calls=[read()]), too_long, Step("The summary."), Step("Done.")])
    assert h.run().text == "Done."
    h = start([too_long, too_long])
    with pytest.raises(ApiError):
        h.run()


# The system prompt


def test_system_prompt_includes_project_instructions(project: Path):
    (project / "CLAUDE.md").write_text("Use tabs.")
    assert "Use tabs." in system_prompt(project)
    (project / "AGENTS.md").write_text("Use spaces.")
    prompt = system_prompt(project, verify="pytest -q")
    assert "Use spaces." in prompt
    assert "Use tabs." not in prompt
    assert "`pytest -q` runs by itself" in prompt


def test_tool_results_stay_under_the_providers_size_cap(start, project: Path):
    (project / "wide.txt").write_text("\n".join("é" * 900 for _ in range(300)))
    h = start([Step(calls=[read("wide.txt")]), Step("ok")], limits=Limits(tool_result_bytes=50_000))
    h.run()
    result = h.results()[0]
    assert len(result.encode()) <= 50_000
    assert result.endswith("[cut: the result was too large]")


def test_random_sessions_never_send_a_broken_request(start, project: Path):
    """Whatever the model, the network and the person do, requests stay valid and in bounds."""
    limits = Limits(messages=40, tool_calls=20)
    rng = random.Random(11)
    problems: list[str] = []

    def script(request: dict[str, Any]) -> Step:
        messages = request["messages"]
        calls = sum(len(m.get("tool_calls") or ()) for m in messages)
        if len(messages) > limits.messages or calls > limits.tool_calls:
            problems.append(f"{len(messages)} messages, {calls} calls")
        try:
            assert_well_formed(messages)
        except AssertionError as err:
            problems.append(str(err))
        choices = [
            read(limit=rng.randint(1, 99)),
            ("read_file", '{"path": "app'),
            ("write_file", {"path": f"f{rng.randint(1, 9)}", "content": str(rng.random())}),
            ("nope", {}),
            ("run_command", "```json\n{'command': 'true',}\n```"),
            ("search", {"pattern": "("}),
        ]
        return rng.choice(
            [
                Step("Done."),
                Step("", thinking="..."),
                Step("half", cut=True),
                Step("long", finish="length"),
                Step(status=503),
                Step(status=400, error={"message": "x", "code": "context_length_exceeded"}),
                *[Step("ok", calls=rng.choices(choices, k=rng.randint(1, 4))) for _ in range(12)],
            ]
        )

    def ask(request: Any, risk: str) -> Decision:
        if rng.random() < 0.1:
            raise KeyboardInterrupt
        return Decision(rng.random() < 0.5, "The user said no.")

    h = start(script, limits=limits, mode="ask", ask=ask, max_steps=30)
    seen = set()
    for turn in range(150):
        try:
            seen.add(h.run(f"task {turn}").status)
        except ApiError:
            seen.add("error")
        assert problems == []
    assert {"done", "interrupted", "loop"} <= seen
    assert h.of("compact")
