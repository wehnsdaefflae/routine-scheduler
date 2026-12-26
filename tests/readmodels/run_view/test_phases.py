"""The phases of a run and of its routine's diagram: which there are, which the newest run is in, and what
each took and where it begins in the transcript."""

import json

from rsched.readmodels.run_view.phases import phase_graph, phase_stats
from servers import authed_client, make_test_server


def _recipe(d, *stages: str) -> None:
    """A routine dir whose main document routes through `stages`, in that order."""
    (d / "stages").mkdir(parents=True, exist_ok=True)
    for name in stages:
        (d / "stages" / f"{name}.md").write_text(f"# Step: {name}\n", encoding="utf-8")
    (d / "main.md").write_text("## Run flow\n" + "".join(
        f"{n}. `stages/{name}.md`\n" for n, name in enumerate(stages, 1)), encoding="utf-8")


def _action(second: int, phase: str = "", *, tokens: int = 0, turn: int | None = None,
            minute: int = 0, **usage) -> dict:
    return {"ts": f"2026-07-15T10:{minute:02d}:{second:02d}+00:00", "type": "assistant_action",
            "payload": {}, "usage": {"in": tokens, "out": 0, **usage},
            **({"phase": phase} if phase else {}), **({"turn": turn} if turn else {})}


def _at(second: int, kind: str, *, minute: int = 0) -> dict:
    return {"ts": f"2026-07-15T10:{minute:02d}:{second:02d}+00:00", "type": kind, "payload": {}}


def _write(run_dir, *events: dict) -> None:
    (run_dir / "transcript.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events),
                                              encoding="utf-8")


def test_the_diagram_is_the_recipes_stages_with_the_newest_runs_phase(tmp_path):
    """The phase its status recorded; what a recipe keeps for itself in its state directory does not
    move the diagram. What is missing or broken reads as empty."""
    d = tmp_path / "r"
    _recipe(d, "one", "two")
    (d / "state").mkdir()
    (d / "state" / "phase.json").write_text(json.dumps({"phase": "ignored"}), encoding="utf-8")
    for ts, phase in (("20260701-070000", "one"), ("20260716-070000", "two")):
        (d / "runs" / ts).mkdir(parents=True)
        (d / "runs" / ts / "status.json").write_text(json.dumps({"phase": phase}),
                                                     encoding="utf-8")
    assert phase_graph(d) == {"phases": [{"name": "one", "desc": "Step: one"},
                                         {"name": "two", "desc": "Step: two"}], "current": "two"}
    (d / "runs" / "20260716-070000" / "status.json").write_text("not json", encoding="utf-8")
    assert phase_graph(d)["current"] == ""
    assert phase_graph(tmp_path / "absent") == {"phases": [], "current": ""}


def test_the_route_serves_the_diagram(tmp_path, make_routine):
    """In the same words."""
    _recipe(make_routine(slug="apir"), "gather")
    with authed_client(make_test_server(tmp_path)) as client:
        body = client.get("/api/routines/apir/phasegraph").json()
    assert [p["name"] for p in body["phases"]] == ["gather"]


def test_a_phase_adds_up_its_turns_its_tokens_and_its_time(tmp_path):
    """The time a call ran is the acting phase's, and the time to the next action is the phase's that
    produced it; what comes before any phase keeps a cell of its own."""
    _write(tmp_path, _at(0, "header"), _action(10, tokens=110), _at(15, "observation"),
           _action(30, "gather", tokens=220, cost=0.5), _at(40, "observation"),
           _action(0, "gather", tokens=55, minute=1), _at(5, "finish", minute=1))
    assert phase_stats(tmp_path) == [
        {"phase": "", "turns": 1, "tokens": 110, "cost": 0.0, "elapsed_s": 15,
         "first_turn": None},
        {"phase": "gather", "turns": 2, "tokens": 275, "cost": 0.5, "elapsed_s": 50,
         "first_turn": None}]


def test_a_phase_names_the_first_turn_recorded_under_it(tmp_path):
    """The page links there. A transcript that numbers no turn has none, as above: a link to turn 0
    would land nowhere."""
    _write(tmp_path, _action(10, turn=1), _action(20, "gather", turn=2),
           _action(30, "gather", turn=3), _action(40, "act", turn=4))
    assert {c["phase"]: c["first_turn"] for c in phase_stats(tmp_path)} == {
        "": 1, "gather": 2, "act": 4}


def test_a_run_without_a_transcript_has_no_phase(tmp_path):
    """An empty list, before the first event."""
    assert phase_stats(tmp_path) == []
