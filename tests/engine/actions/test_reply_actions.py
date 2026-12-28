"""What one reply's actions do: they run in the order written, inside one turn, stop at the
first failure, and whatever did not run is named NOT EXECUTED with the reason."""

import json
from typing import ClassVar

import pytest
import yaml

from helpers import server_for
from rsched.config import load_routine
from rsched.core.schema_guard import SchemaViolation
from rsched.endpoints.base import Completion
from rsched.engine.actions import chain
from rsched.engine.actions.replyactions import (
    UNREADABLE_BESIDE_CALL,
    reply_actions,
    unexecuted_note,
    unexecuted_row,
    written_actions,
)
from rsched.engine.loop import hold
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.render import format_observation
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file

EDIT = {"say": "Adding the two fields to ProbeOutcome.", "kind": "edit_file",
        "path": "models.py", "anchor": "a", "replacement": "b"}
READ = {"say": "Fields added. Now reading the runner.", "kind": "read_file",
        "path": "runner.py"}


def test_the_text_action_comes_first_and_the_call_after_it():
    """A model may write one action as JSON text and then make the call that presupposes it."""
    assert reply_actions(Completion(text=json.dumps(EDIT), parsed=READ)) == [EDIT, READ]


def test_two_text_actions_in_one_reply_are_both_read_in_order():
    """With no tool at all a thinking model still writes two, as two text blocks."""
    text = json.dumps(EDIT) + "\n" + json.dumps(READ)
    assert reply_actions(Completion(text=text)) == [EDIT, READ]


def test_an_action_written_twice_is_one_action():
    """The same object twice, narration aside, runs once with nothing to report: a duplicate named
    as not run would invite the run to repeat an edit."""
    assert reply_actions(Completion(text=json.dumps(EDIT), parsed=EDIT)) == [EDIT]
    retold = {**EDIT, "say": "Same edit, said differently.", "note": "n"}
    assert reply_actions(Completion(text=json.dumps(retold), parsed=EDIT)) == [retold]


def test_an_action_quoted_inside_another_is_not_a_second_one():
    outer = {"say": "Saving the fixture.", "kind": "write_file", "path": "f.json",
             "content": json.dumps(READ)}
    assert written_actions(json.dumps(outer)) == [outer]


def test_prose_beside_a_call_is_not_an_action_and_a_lone_reply_still_parses():
    assert reply_actions(Completion(text="Reading the runner next.", parsed=READ)) == [READ]
    assert reply_actions(Completion(text='{"note": "no kind here"}')) == [{"note": "no kind here"}]
    with pytest.raises(SchemaViolation):
        reply_actions(Completion(text="no json at all"))


def test_an_unreadable_text_action_beside_a_call_runs_neither():
    """The one shape in which the engine cannot know what came first: it runs nothing and asks
    for the one action, rather than run the call that may presuppose the unreadable one."""
    broken = '{"say": "Adding the import", "kind": "edit_file", "path": "r.py", "anchor": '
    with pytest.raises(SchemaViolation) as exc:
        reply_actions(Completion(text=broken, parsed=READ))
    assert exc.value.problems == [UNREADABLE_BESIDE_CALL]


@pytest.mark.parametrize("broken", [
    '{"tool": "edit_file", "arguments": {"path": "r.py", "anchor": ',
    '{"name": "write_file", "say": "Saving it.", "path": "r.py", "content": "x',
    '{"tool": "Bash", "input": {"say": "Listing the folder.", "command": "ls',
], ids=["tool-arguments", "flat", "unknown-tool"])
def test_an_unreadable_envelope_beside_a_call_runs_neither(broken):
    """It says `tool` where an action says `kind`, and it is the action the reply wrote first."""
    with pytest.raises(SchemaViolation) as exc:
        reply_actions(Completion(text=broken, parsed=READ))
    assert exc.value.problems == [UNREADABLE_BESIDE_CALL]


@pytest.mark.parametrize("quoted", [
    '{"name": "report", "size": ', '{"name": "viewer", "input": {"x": ',
    'The entry {"name": "report", "arguments": "none"} is a name in a list.'])
def test_unreadable_data_that_only_has_a_name_is_no_action(quoted):
    assert reply_actions(Completion(text=quoted, parsed=READ)) == [READ]


def test_a_readable_action_does_not_make_an_unreadable_one_beside_it_disappear():
    """The case the 1.0.0 rework reported and did not fix: with a readable action present the
    refusal was skipped, the leftover was swept into `_split`'s `rest`, and `unexecuted_note`
    reports only what the engine READ — so the run was told nothing and believed its whole
    reply had been seen. It cannot detect the loss and cannot re-emit the action (F1101)."""
    broken = '{"say": "Adding the import", "kind": "edit_file", "path": "r.py", "anchor": '
    text = json.dumps(READ) + "\n" + broken
    with pytest.raises(SchemaViolation) as exc:
        reply_actions(Completion(text=text, parsed=None))
    [problem] = exc.value.problems
    assert "1 readable action" in problem
    assert "edit_file" in problem, "the refusal must name WHICH envelope could not be read"
    assert "Nothing ran" in problem


def test_the_refusal_names_the_unreadable_one_beside_a_call_too():
    """Same shape with the readable action arriving as a CALL rather than as text."""
    broken = '{"tool": "write_file", "say": "Saving it.", "arguments": {"path": "r.py", '
    with pytest.raises(SchemaViolation) as exc:
        reply_actions(Completion(text=json.dumps(EDIT) + "\n" + broken, parsed=READ))
    [problem] = exc.value.problems
    assert "write_file" in problem and problem != UNREADABLE_BESIDE_CALL


def test_a_readable_action_beside_unreadable_DATA_still_runs():
    """The refusal must not widen: a half-written JSON blob that names no action is data the
    reply quoted, and refusing it would cost a run every turn that mentions one."""
    text = json.dumps(READ) + '\nThe row {"name": "report", "size": '
    assert reply_actions(Completion(text=text, parsed=None)) == [READ]


SEARCH = {"say": "Looking the runner up.", "kind": "code-search", "args": ["runner"]}
UNKNOWN = {"say": "Reading the photo library.", "kind": "immich", "args": ["album"]}


@pytest.mark.parametrize("odd", [SEARCH, UNKNOWN], ids=["alias-spelling", "unknown-kind"])
def test_an_action_of_a_kind_the_enum_lacks_is_never_dropped(odd):
    """An accepted spelling runs and an unknown kind is refused by name, in its place in the reply.
    Read as no action at all, it would vanish and the run would believe it had happened."""
    text = json.dumps(odd) + "\n" + json.dumps(EDIT)
    assert reply_actions(Completion(text=text)) == [odd, EDIT]
    assert reply_actions(Completion(text=json.dumps(odd), parsed=EDIT)) == [odd, EDIT]
    assert reply_actions(Completion(text="", parsed=EDIT, parsed_rest=[odd, READ])) == [
        EDIT, odd, READ]


@pytest.mark.parametrize("envelope", [
    {"action": EDIT},
    {"tool": "edit_file", "arguments": {k: v for k, v in EDIT.items() if k != "kind"}},
    {"name": "edit_file", **{k: v for k, v in EDIT.items() if k != "kind"}},
], ids=["action", "tool-arguments", "flat"])
def test_an_action_written_in_an_envelope_beside_another_is_never_dropped(envelope):
    """The checks unwrap a tool-call envelope, so the reader counts one as the action it holds."""
    text = json.dumps(envelope)
    assert reply_actions(Completion(text=text, parsed=READ)) == [EDIT, READ]
    assert reply_actions(Completion(text=f"{json.dumps(READ)} {text}")) == [READ, EDIT]
    assert reply_actions(Completion(text=text, parsed=EDIT)) == [EDIT]      # written twice, run once
    assert reply_actions(Completion(text=json.dumps(EDIT), parsed=envelope)) == [EDIT]


@pytest.mark.parametrize("data", [
    {"name": "report", "size": 3}, {"action": "deploy"}, {"action": {"kind": "folder"}},
    {"input": {"x": 1}}])
def test_quoted_data_shaped_like_an_envelope_is_no_action(data):
    assert reply_actions(Completion(text=json.dumps(data), parsed=READ)) == [READ]


def test_a_chained_call_of_an_unknown_kind_is_named_not_executed(make_routine, scripted):
    d = make_routine(slug="chain0")
    ep = scripted([Completion(text="", parsed=write_file("state/a.txt"),
                              parsed_rest=[UNKNOWN, write_file("state/b.txt")],
                              usage={"in": 1, "out": 1}),
                   finish(summary="done")])
    status, _ = run_routine(d, server_for(d), run_ts="20261023-141100")
    assert status == "ok"
    assert (d / "state" / "a.txt").exists() and not (d / "state" / "b.txt").exists()
    told = ep.calls[1]["messages"][-1]["content"]
    assert "NOT EXECUTED" in told and UNKNOWN["say"] in told and "immich" in told


def test_an_accepted_spelling_without_a_say_is_still_an_action_and_quoted_data_is_not():
    """A missing `say` is the checks' to name, as it is for a kind of the enum; an object that only
    happens to have a `kind` is data."""
    mute = {k: v for k, v in SEARCH.items() if k != "say"}
    text = f'{json.dumps(EDIT)} {json.dumps(mute)} {json.dumps({"kind": "folder", "name": "x"})}'
    assert reply_actions(Completion(text=text)) == [EDIT, mute]


@pytest.mark.parametrize(("later", "why"), [
    ({"say": "Done.", "kind": ["finish"]}, "did not pass the checks"),
    ({"say": "No kind at all."}, "'kind' is a required property"),
    ({"action": finish(summary="claimed too early")}, "only runs as a reply's FIRST action"),
    ({"tool": "finish", "arguments": finish(summary="claimed too early")},
     "only runs as a reply's FIRST action"),
], ids=["kind-is-a-list", "no-kind", "wrapped-finish", "tool-envelope-finish"])
def test_a_malformed_or_wrapped_later_call_is_named_and_never_run(make_routine, scripted,
                                                                  later, why):
    """A later call of any shape stops the chain with its reason: it neither crashes the run nor
    slips a claim past the rule that a claim opens its reply."""
    d = make_routine(slug="chain-odd")
    ep = scripted([Completion(text="", parsed=write_file("state/a.txt"), parsed_rest=[later],
                              usage={"in": 1, "out": 1}),
                   finish(summary="really done")])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261023-141200")
    assert status == "ok"
    assert (run_dir / "result.md").read_text().startswith("really done")
    told = ep.calls[1]["messages"][-1]["content"]
    assert "NOT EXECUTED" in told and why in told
    events, _ = read_events(run_dir / "transcript.jsonl")
    assert [e["payload"]["kind"] for e in events if e["type"] == "assistant_action"] == [
        "write_file", "finish"]


def test_the_note_names_each_unrun_action_its_claim_and_why_it_stopped():
    assert unexecuted_note([]) == "" and unexecuted_note(None) == ""
    one = unexecuted_note([unexecuted_row(READ)], "the action above FAILED")
    assert "carried 2 actions" in one and "The last one did NOT run" in one
    assert "the action above FAILED." in one          # WHY, so the run does not stop chaining
    assert "read_file path=runner.py" in one and '"Fields added. Now reading the runner."' in one
    two = unexecuted_note([unexecuted_row(READ), unexecuted_row(EDIT)], "the budget is spent")
    assert "carried 3 actions" in two and "The remaining 2 did NOT run, and nothing they" in two
    obs = {"kind": "write_file", "path": "x", "bytes": 1, "chain_stopped": "the action above "
           "FAILED", "not_executed": [unexecuted_row(READ)]}
    assert format_observation(obs).endswith(one)


def test_a_two_action_reply_runs_the_first_when_chaining_is_off(make_routine, scripted):
    """With the routine's `chain_actions` off only the first action runs; the next prompt names the
    second with its own claim and says why it did not."""
    d = make_routine(slug="dual")
    configure(d, chain_actions=False)
    first = write_file("state/first.txt", content="1", say="Writing the first file.")
    second = write_file("state/second.txt", content="2",
                        say="First file written. Now the second.")
    ep = scripted([Completion(text=json.dumps(first), parsed=second,
                              usage={"in": 1, "out": 1}),
                   write_file("state/after.txt", say="Writing after the note."),
                   finish(summary="done")])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261010-090000")
    assert status == "ok"
    assert (d / "state" / "first.txt").exists()
    assert not (d / "state" / "second.txt").exists()
    seen = ep.calls[1]["messages"]
    assert json.loads(seen[-2]["content"]) == first          # the turn IS the first action
    assert "NOT EXECUTED" in seen[-1]["content"]
    assert "First file written. Now the second." in seen[-1]["content"]
    events, _ = read_events(run_dir / "transcript.jsonl")
    obs = next(e["payload"] for e in events if e["type"] == "observation")
    assert obs["not_executed"] == [unexecuted_row(second)]
    later = [e["payload"] for e in events if e["type"] == "observation"][1:]
    assert all("not_executed" not in p for p in later)       # one turn's list, never carried
    assert all(e.get("chained") is None for e in events if e["type"] == "assistant_action")


def read(path, say="Reading it."):
    return {"say": say, "kind": "read_file", "path": path}


def reply(*actions, usage=None):
    """One model reply carrying `actions` in order: every one but the last as JSON in the text, the
    last as the tool call."""
    text = "\n".join(json.dumps(a) for a in actions[:-1])
    return Completion(text=text, parsed=actions[-1], usage=usage or {"in": 1, "out": 1})


def configure(directory, **fields) -> None:
    cfg = yaml.safe_load((directory / "routine.yaml").read_text(encoding="utf-8"))
    (directory / "routine.yaml").write_text(yaml.safe_dump(cfg | fields), encoding="utf-8")


def actions_of(events):
    return [(e["turn"], e["payload"]["kind"], e.get("chained"))
            for e in events if e["type"] == "assistant_action"]


def test_every_action_of_one_reply_runs_in_the_order_it_was_written(make_routine, scripted):
    d = make_routine(slug="chain1")
    ep = scripted([reply(write_file("state/a.txt", content="a"),
                         write_file("state/b.txt", content="b"),
                         write_file("state/c.txt", content="c")),
                   finish(summary="done")])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261023-140000")
    assert status == "ok"
    assert [(d / "state" / f"{n}.txt").read_text() for n in "abc"] == ["a", "b", "c"]
    events, _ = read_events(run_dir / "transcript.jsonl")
    # ONE turn, three actions — a chain is one model call, and that is what it saves
    assert actions_of(events)[:3] == [(1, "write_file", None), (1, "write_file", 2),
                                      (1, "write_file", 3)]
    assert len(ep.calls) == 2                       # the chain, then the finish turn


def test_the_results_arrive_together_at_the_start_of_the_next_turn(make_routine, scripted):
    """Terminal-style: nothing is posted to the model between elements, and the next turn's
    prompt carries every observation in order."""
    d = make_routine(slug="chain2")
    ep = scripted([reply(write_file("state/one.txt"), write_file("state/two.txt")),
                   finish(summary="done")])
    run_routine(d, server_for(d), run_ts="20261023-140100")
    seen = ep.calls[1]["messages"]
    assert [m["role"] for m in seen[-4:]] == ["assistant", "user", "assistant", "user"]
    assert json.loads(seen[-4]["content"])["path"] == "state/one.txt"
    assert "state/one.txt" in seen[-3]["content"]
    assert json.loads(seen[-2]["content"])["path"] == "state/two.txt"
    assert "state/two.txt" in seen[-1]["content"]


def test_the_chain_stops_at_the_first_failed_action(make_routine, scripted):
    """`&&`: the actions after a failure were written for a world where it succeeded."""
    d = make_routine(slug="chain3")
    doomed = {"say": "Reading a file that is not there.", "kind": "read_file",
              "path": "state/missing.txt"}
    after = write_file("state/after.txt", content="x", say="Now writing, as if the read worked.")
    ep = scripted([reply(write_file("state/before.txt"), doomed, after),
                   finish(summary="done")])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261023-140200")
    assert status == "ok"
    assert (d / "state" / "before.txt").exists()
    assert not (d / "state" / "after.txt").exists()
    events, _ = read_events(run_dir / "transcript.jsonl")
    stopped = next(e["payload"] for e in events if e["type"] == "observation"
                   and e["payload"].get("chain_stopped"))
    assert "stops at its first failure" in stopped["chain_stopped"]
    assert stopped["not_executed"][0]["action"].startswith("write_file path=state/after.txt")
    told = ep.calls[1]["messages"][-1]["content"]
    assert "NOT EXECUTED" in told and "as if the read worked" in told


def test_a_finish_written_after_another_action_does_not_run(make_routine, scripted):
    """Its summary and accounting were written before that action's result existed."""
    d = make_routine(slug="chain4")
    scripted([reply(write_file("state/work.txt"), finish(summary="all done")),
              finish(summary="really done")])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261023-140300")
    assert status == "ok"
    # the summary is the subject; result.md also carries the engine's list of files
    result = (run_dir / "result.md").read_text()
    assert result.startswith("really done")
    assert "all done" not in result
    events, _ = read_events(run_dir / "transcript.jsonl")
    stopped = next(e["payload"] for e in events if e["type"] == "observation"
                   and e["payload"].get("chain_stopped"))
    assert "only runs as a reply's FIRST action" in stopped["chain_stopped"]


def test_a_finish_as_the_first_action_ends_the_run_and_nothing_after_it_runs(make_routine,
                                                                            scripted):
    """A finish IS allowed to open a reply — it is the actions written after it that never
    run, because the run ends there."""
    d = make_routine(slug="chain5")
    scripted([write_file("state/work.txt"),
              reply(finish(summary="stopping here"), write_file("state/never.txt"))])
    status, _ = run_routine(d, server_for(d), run_ts="20261023-140400")
    assert status == "ok"
    assert (d / "state" / "work.txt").exists()
    assert not (d / "state" / "never.txt").exists()


def test_a_chained_action_meets_the_same_checks_as_the_first(make_routine, scripted):
    """Every element is validated, so a chain is no hole in the permission model; one that fails
    the checks stops it."""
    d = make_routine(slug="chain6")
    forbidden = {"say": "Running a shell nobody granted.", "kind": "shell",
                 "command": "echo sneaky"}
    ep = scripted([reply(write_file("state/ok.txt"), forbidden, write_file("state/no.txt")),
                   finish(summary="done")])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261023-140500")
    assert status == "ok"
    assert (d / "state" / "ok.txt").exists() and not (d / "state" / "no.txt").exists()
    events, _ = read_events(run_dir / "transcript.jsonl")
    stopped = next(e["payload"] for e in events if e["type"] == "observation"
                   and e["payload"].get("chain_stopped"))
    assert "did not pass the checks" in stopped["chain_stopped"]
    assert not [e for e in events if e["type"] == "assistant_action"
                and e["payload"]["kind"] == "shell"]
    told = ep.calls[1]["messages"][-1]["content"]
    assert "NOT EXECUTED" in told and "did not pass the checks" in told


def test_a_read_in_the_same_chain_does_not_ground_an_overwrite(make_routine, scripted,
                                                               tmp_path):
    """The write-grounding gate: the model has NOT seen what an earlier element read — the
    result arrives next turn — so a chained read may not authorize destroying that file."""
    outside = tmp_path / "project"
    outside.mkdir()
    target = outside / "owned.txt"
    target.write_text("precious", encoding="utf-8")
    d = make_routine(slug="chain7")
    configure(d, fs_write_roots=[str(outside)])
    overwrite = {"say": "Replacing it.", "kind": "write_file", "path": str(target),
                 "content": "clobbered"}
    scripted([reply(read(str(target)), overwrite), finish(summary="done")])
    status, _ = run_routine(d, server_for(d), run_ts="20261023-140600")
    assert status == "ok"
    assert target.read_text() == "precious"


def test_a_read_in_an_earlier_turn_still_grounds_a_later_overwrite(make_routine, scripted,
                                                                  tmp_path):
    """The other half: once the run has READ the result, the next turn is grounded as always."""
    outside = tmp_path / "project"
    outside.mkdir()
    target = outside / "owned.txt"
    target.write_text("precious", encoding="utf-8")
    d = make_routine(slug="chain8")
    configure(d, fs_write_roots=[str(outside)])
    scripted([reply(read(str(target)), write_file("state/note.txt")),
              {"say": "Now I have read it.", "kind": "write_file", "path": str(target),
               "content": "knowingly replaced"},
              finish(summary="done")])
    status, _ = run_routine(d, server_for(d), run_ts="20261023-140700")
    assert status == "ok"
    assert target.read_text() == "knowingly replaced"


def test_a_routine_that_never_mentions_the_switch_chains(make_routine):
    """A missing key reads as on: nothing writes this field but a user turning it off."""
    d = make_routine(slug="chain10")
    cfg, problems = load_routine(d)
    assert problems == []
    assert cfg.chain_actions is True
    configure(d, chain_actions=False)
    cfg, problems = load_routine(d)
    assert problems == [] and cfg.chain_actions is False


def test_a_reply_may_not_run_more_than_the_cap(make_routine, scripted):
    d = make_routine(slug="chain11")
    many = [write_file(f"state/f{i}.txt") for i in range(chain.MAX_CHAIN + 3)]
    ep = scripted([reply(*many), finish(summary="done")])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261023-140900")
    assert status == "ok"
    written = sorted(p.name for p in (d / "state").glob("f*.txt"))
    assert len(written) == chain.MAX_CHAIN
    events, _ = read_events(run_dir / "transcript.jsonl")
    stopped = next(e["payload"] for e in events if e["type"] == "observation"
                   and e["payload"].get("chain_stopped"))
    assert f"at most {chain.MAX_CHAIN} actions" in stopped["chain_stopped"]
    assert "NOT EXECUTED" in ep.calls[1]["messages"][-1]["content"]


def test_a_chain_is_one_turn_for_the_budget(make_routine,
                                                                            scripted):
    """Two actions in one reply spend one turn."""
    d = make_routine(slug="chain12")
    scripted([reply(write_file("state/x.txt"), write_file("state/y.txt")),
              finish(summary="done")])
    status, run_dir = run_routine(d, server_for(d), run_ts="20261023-141000")
    assert status == "ok"
    status_doc = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    assert status_doc["turn"] == 2                 # the chain's one turn, then the finish


@pytest.mark.parametrize(("obs", "expected"), [
    ({"kind": "read_file", "error": "no such file"}, "stops at its first failure"),
    ({"kind": "util", "exit": 1}, "stops at its first failure"),
    ({"kind": "reminder_hold", "reminder": "rem-1"}, "was HELD"),
    ({"kind": "util", "exit": 0, "cancelled": True}, "cancelled from outside"),
])
def test_what_stops_a_chain(obs, expected):
    """The stop conditions, each asked of the one predicate that already classifies it."""
    assert ("was HELD" in expected) == hold.is_hold(obs)
    reason = chain._stop_reason(_FakeLoop(), obs)
    assert reason is not None and expected in reason


class _FakeLoop:
    """The least a `_stop_reason` call needs: a queue with something in it, no abort, budget
    left. Everything it asks of the loop and nothing else."""

    chain_queue: ClassVar[list[dict]] = [{"kind": "read_file", "path": "x"}]
    chain_run = 1

    class ctx:  # noqa: N801 — a stand-in, not a type
        @staticmethod
        def budget_spent():
            return None

    @staticmethod
    def _aborted():
        return False
