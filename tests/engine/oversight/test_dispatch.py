"""What travels UP to a supervisor, read off the run's own transcript with no model: the goal and
the stopping conditions the run is held to, the raw `say` line of every action in the window, and
the counts and repetitions a self-report cannot fake."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from rsched.config.routine import RoutineConfig
from rsched.engine.oversight import dispatch


def _action(turn, kind, say, **extra):
    return {"type": "assistant_action", "turn": turn, "payload": {"kind": kind, "say": say, **extra}}


def _observed(turn, **payload):
    return {"type": "observation", "turn": turn, "payload": payload}


@pytest.fixture
def build(tmp_path):
    """`build(events, since=0, turn=…)`: the dispatch over a transcript of `events`."""
    def _build(events, *, since=0, turn=4):
        path = tmp_path / "transcript.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        return dispatch.build_dispatch(path, goal="Ship the thing.", since_turn=since, turn=turn,
                                       budget={"turns_left": 97})
    return _build


# --- the window ----------------------------------------------------------------------------

def test_a_dispatch_carries_the_worker_s_own_lines_and_the_counts(build):
    """The lines are raw: the party under suspicion must not be the only witness, and a summary
    would make it one. The counts beside them come from the engine."""
    says = ["Looking at the config.", "Reading the other half.", "Writing the result."]
    out = build([{"type": "header", "run_id": "r:1", "routine": "r"},
                 _action(1, "read_file", says[0]), _action(2, "read_file", says[1]),
                 _action(3, "write_file", says[2])])
    assert out["says"] == says
    assert out["histogram"] == {"read_file": 2, "write_file": 1}
    assert out["goal"] == "Ship the thing." and out["budget"] == {"turns_left": 97}
    assert out["turn"] == 4
    for asked, question in zip(("have achieved", "do next", "stuck on"), out["worker_questions"],
                               strict=True):
        assert asked in question


def test_a_run_with_no_budget_or_stopping_conditions_still_has_a_dispatch(tmp_path):
    """The supervisor reads one shape: what is not known is empty, never a missing key."""
    path = tmp_path / "transcript.jsonl"
    path.write_text("", encoding="utf-8")
    out = dispatch.build_dispatch(path, goal="g", since_turn=0, turn=1)
    assert out["budget"] == {} and out["stopping"] is None


@pytest.mark.parametrize(("since", "says"), [(4, ["say 5", "say 6", "say 7"]), (7, [])],
                         ids=["since the last rung", "nothing since"])
def test_a_dispatch_covers_only_the_turns_since_the_last_rung(build, since, says):
    """Turns another rung judged are not judged again. A window in which nothing was done is
    still a dispatch: that is the signal."""
    out = build([_action(n, "read_file", f"say {n}") for n in range(1, 8)], since=since, turn=7)
    assert out["says"] == says
    assert out["since_turn"] == since
    assert sum(out["histogram"].values()) == len(says)


# --- repetition ----------------------------------------------------------------------------

FETCH = {"name": "web-request", "args": ["http://x"]}


def test_a_call_made_more_than_twice_is_named(build):
    """The engine sees a loop without asking the worker, and twice is not one."""
    twice = [_action(1, "util", "Fetch.", **FETCH), _action(2, "util", "Fetch.", **FETCH),
             _action(3, "read_file", "Something else.")]
    assert build(twice)["repetition"] == []
    [signal] = build([*twice, _action(4, "util", "Fetch.", **FETCH)])["repetition"]
    assert "3" in signal and "web-request" in signal


@pytest.mark.parametrize("failed", [{"ok": False, "text": "exit=2: usage"},
                                    {"kind": "util", "name": "web-request", "exit": 2}],
                         ids=["an ok flag", "an exit code"])
def test_a_failed_call_retried_unchanged_is_named(build, failed):
    """An observation says failure in either shape. Repeating a call that worked is none."""
    out = build([_action(1, "util", "Fetch.", **FETCH), _observed(1, **failed),
                 _action(2, "util", "Fetch again.", **FETCH),
                 _observed(2, kind="util", name="web-request", exit=0),
                 _action(3, "util", "And again, though it worked.", **FETCH)])
    assert [s for s in out["repetition"] if "unchanged" in s] == [
        "a util:web-request action failed at turn 1 and was retried unchanged at turn 2"]


# --- what the run is for -------------------------------------------------------------------

RECIPE = """# Worker

## Done when

- d1 — the queue is empty
- d2 · publish — the page is live
"""


def _loop(tmp_path, *, recipe=RECIPE, instruction="", goals=()):
    """A loop over a REAL RoutineConfig: a stand-in could carry fields that production has not."""
    if recipe:
        (tmp_path / "main.md").write_text(recipe, encoding="utf-8")
    routine = RoutineConfig(slug="worker", name="Worker", dir=str(tmp_path))
    return SimpleNamespace(ctx=SimpleNamespace(routine=routine, goals=list(goals)),
                           instruction=instruction)


def test_a_scheduled_run_s_goal_is_its_recipe_s_done_when(tmp_path):
    """It has no instruction text, and its display name is no goal (F803)."""
    goal = dispatch.run_goal(_loop(tmp_path))
    assert "d1" in goal and "the queue is empty" in goal
    assert "d2" in goal and "the page is live" in goal
    assert "Worker" not in goal


def test_a_child_run_s_goal_is_its_prompt_verbatim(tmp_path):
    """It carries the real text, and so does a conversation."""
    loop = _loop(tmp_path, instruction="Ship the thing the operator decided.")
    assert dispatch.run_goal(loop) == "Ship the thing the operator decided."


@pytest.mark.parametrize("recipe", ["", "# Worker\n\nno such section here\n"],
                         ids=["no recipe", "no Done when"])
def test_a_run_with_no_goal_is_visibly_without_one(tmp_path, recipe):
    """A label put in its place would read as a goal."""
    loop = _loop(tmp_path, recipe=recipe)
    assert dispatch.run_goal(loop) == ""
    assert dispatch.stopping_conditions(loop) == []


def test_the_stopping_conditions_are_the_ones_the_finish_is_held_to(tmp_path):
    """The recipe's lines, the open finish-line outcomes and the open goals a person asked for, so
    supervisor and finish gate cannot disagree."""
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "finish-line.json").write_text(json.dumps({"until": "", "outcomes": [
        {"id": "g1", "text": "the mirror is live", "judge": "run", "status": "open"}]}),
        encoding="utf-8")
    lines = dispatch.stopping_conditions(_loop(tmp_path, goals=[
        {"id": "b1", "status": "open", "text": "the operator can read it"},
        {"id": "b2", "status": "met", "text": "already done"}]))
    assert [line.split(" ")[0] for line in lines] == ["d1", "d2", "g1", "b1"]
    assert "the mirror is live" in lines[2] and "(run judges)" in lines[2]
    assert "(asked by a person)" in lines[3]
