"""What the run page says about supervision: which rung is current, what the last one ruled, how many
turns to the next, and why a look was skipped."""

from __future__ import annotations

import json
from pathlib import Path

from rsched.core import memo
from rsched.readmodels.run_view.ladder import ladder_state


def _dispatch(rung: int = 1, turn: int = 20) -> dict:
    return {"type": "oversight_dispatch",
            "payload": {"rung": rung, "reason": "interval", "turn": turn, "since_turn": 1,
                        "oversight_turns": 11}}


def _directive(verdict: str = "on_track", disposition: str = "continue") -> dict:
    return {"type": "oversight_directive",
            "payload": {"rung": 1, "verdict": verdict, "disposition": disposition,
                        "next_rung_in": 6, "next_look": ""}}


def _run(run_dir: Path, *events: dict) -> Path:
    memo.reset()
    (run_dir / "transcript.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events),
                                              encoding="utf-8")
    return run_dir


def test_a_run_nobody_supervised_has_no_ladder(tmp_path):
    """None and not an empty record: a card that is always there teaches a reader to ignore it."""
    run = _run(tmp_path, {"type": "assistant_action", "turn": 1,
                          "payload": {"kind": "util", "say": "hi"}})
    assert ladder_state(run) is None


def test_the_ladder_says_the_rung_its_ruling_and_the_turns_to_the_next(tmp_path):
    """Counted from the turn the rung was sent out on, as the engine counts it, and never below
    none."""
    run = _run(tmp_path, _dispatch(turn=20), _directive("off_track", "redirect"))
    state = ladder_state(run, turn=23)
    assert (state["rung"], state["verdict"], state["disposition"], state["last"]) == (
        1, "off_track", "redirect", "ruled")
    assert (state["dispatched"], state["skipped"]) == (1, 0)
    assert [ladder_state(run, turn=t)["turns_to_next"] for t in (23, 26, 99)] == [3, 0, 0]


def test_a_skipped_look_is_kept_with_its_reason(tmp_path):
    """Without it a run whose supervision never happened reads like a healthy one."""
    state = ladder_state(_run(tmp_path, {"type": "oversight_skipped", "payload": {
        "rung": 2, "reason": "the supervise-a-run pattern is not in the library"}}), turn=40)
    assert (state["last"], state["skipped"], state["dispatched"]) == ("skipped", 1, 0)
    assert "supervise-a-run" in state["last_reason"]
    assert state["turns_to_next"] is None


def test_a_finished_run_has_no_next_rung(tmp_path):
    """It is read without a live turn; and a rung that ended without a ruling was silent."""
    state = ladder_state(_run(tmp_path, _dispatch(), _directive(), {
        "type": "oversight_no_directive", "payload": {"rung": 2, "status": "failed"}}), turn=0)
    assert (state["turns_to_next"], state["rung"], state["last"]) == (None, 2, "silent")


def test_reading_a_live_run_every_turn_keeps_one_entry(tmp_path):
    """The turn feeds the countdown alone. In the cache's key it would store an entry a turn that
    nothing reads again, and push out the ones that are."""
    run = _run(tmp_path, _dispatch(), _directive())
    before = len(memo._cache)
    for turn in range(20, 60):
        ladder_state(run, turn=turn)
    assert len(memo._cache) == before + 1
