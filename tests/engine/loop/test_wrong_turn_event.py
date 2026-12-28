"""`wrong_turn_detected`: a turn that came back well-formed and wrong files one durable health row,
once per (reason, turn), carrying the model, whether the provider held the reply to the grammar,
and a bounded specimen of the action — its capped head, which patterns are matched against, plus the
END of a longer one, where a refusal's evidence usually is. It is a measurement: the run goes exactly
as it would have."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import health_events, server_for
from rsched.engine.actions.canon import canon
from rsched.engine.loop import wrongturn
from rsched.engine.loop.runtime import run_routine
from rsched.health.vocab import EVENTS, REPEAT_COOLDOWN_HOURS
from rsched.redaction import commandscreen
from rsched.redaction.marker import redaction
from rsched.runs.transcript import read_events
from rsched.secrets import store as secrets
from scripted_endpoint import ScriptedRegistry, finish
from servers import authed_client, make_test_server

TS = "20261019-090000"

#: A valid, side-effect-free action: the turn that lands after a rejection.
READ = {"say": "Reading the recipe.", "kind": "read_file", "path": "main.md"}
PROSE = "utter prose, no JSON at all"
#: An action that PARSES as an object and fails validation (`edit_file` requires `anchor`), and
#: the rendering a later reader greps for, written out rather than taken from the renderer.
HALF_EDIT = {"say": "Fixing the typo.", "kind": "edit_file", "path": "src/auth.py"}
HALF_EDIT_LINE = "edit_file path=src/auth.py"

#: The keys every health row carries; every other key belongs to its event's own vocabulary.
COMMON_KEYS = frozenset({"ts", "event", "routine", "run_id", "detail"})


def _rows(home: Path) -> list[dict]:
    return health_events(home, event=wrongturn.EVENT)


def _run(make_routine, scripted, replies, *, slug="wrongr", schema_mode=None):
    """One scripted run: (routines_home, endpoint, status, transcript events). `schema_mode`
    "none" is an endpoint that enforces no grammar on the wire."""
    d = make_routine(slug=slug)
    ep = scripted(replies)
    if schema_mode is not None:
        ep.schema_mode = schema_mode
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    events, _ = read_events(run_dir / "transcript.jsonl")
    return d.parent, ep, status, events


@pytest.mark.parametrize(("replies", "filed"), [
    pytest.param([PROSE, READ], [("schema_rejected", 1)], id="a-rejected-reply"),
    pytest.param(["the same reply", "the same reply", READ],
                 [("schema_rejected", 1), ("repeat_invalid", 1)],
                 id="a-correction-that-taught-nothing"),
    pytest.param(["prose, attempt one", "different prose, attempt two", READ],
                 [("schema_rejected", 1), ("repeat_invalid", 1)],
                 id="the-same-mistake-in-other-words"),
    pytest.param([READ, READ, READ], [("action_repeat", 3)], id="a-valid-action-repeated"),
    pytest.param([READ, {**READ, "path": "LEDGER.md"}], [], id="nothing-wrong"),
])
def test_each_way_a_turn_can_be_wrong_files_one_row(make_routine, scripted, replies, filed):
    home, _ep, status, _events = _run(make_routine, scripted, [*replies, finish()])
    assert status == "ok"
    rows = _rows(home)
    assert [(r["reason"], r["turn"]) for r in rows] == filed
    for row in rows:
        assert row["reason"] in wrongturn.REASONS and row["detail"] and row["model"]
        assert row["routine"] == "wrongr" and row["run_id"].endswith(TS)


def test_a_turn_that_spends_every_attempt_files_each_reason_once(make_routine, scripted):
    """The turn is the unit a rate is read over: its third rejection repeats a reason already on
    file, so it adds only that the attempts are spent."""
    home, _ep, status, _events = _run(make_routine, scripted,
                                      ["nope", "still nope", "nope again"])
    assert status == "failed"
    assert [(r["reason"], r["turn"]) for r in _rows(home)] == [
        ("schema_rejected", 1), ("repeat_invalid", 1), ("attempts_exhausted", 1)]


def test_a_repeated_action_is_filed_at_the_turn_the_run_is_warned(make_routine, scripted):
    """One reading of "the run is stuck", not two that drift apart."""
    home, _ep, _status, events = _run(make_routine, scripted, [READ, READ, READ, finish()])
    warned = [e["turn"] for e in events if e["type"] == "observation"
              and "ENGINE WARNING" in e["payload"].get("tails", "")]
    [row] = _rows(home)
    assert warned == [row["turn"]] and row["streak"] == 3


@pytest.mark.parametrize(("schema_mode", "enforced"), [(None, True), ("none", False)])
def test_a_rejection_records_whether_the_wire_enforced_the_grammar(make_routine, scripted,
                                                                   schema_mode, enforced):
    """Under an enforced grammar the contract itself let the reply through; without one the model
    had only the prompt. False is written out, because an absent field reads as unmeasured."""
    home, _ep, _status, _events = _run(make_routine, scripted, [PROSE, READ, finish()],
                                       schema_mode=schema_mode)
    [row] = _rows(home)
    assert row["wire_schema"] is enforced


def test_filing_a_row_changes_nothing_about_the_run(make_routine, scripted, monkeypatch):
    """Beside a clean run: every turn resolves the same models and efforts and asks under the same
    schema, the one rejection costs one attempt, and the same actions land. The resolution is read
    where a turn makes it, because the scripted endpoint answers alike whatever it was asked for."""
    resolved: list[tuple[dict, dict]] = []
    chain = ScriptedRegistry.for_model_chain
    monkeypatch.setattr(ScriptedRegistry, "for_model_chain", lambda self, kind, models, efforts: (
        resolved.append((dict(models or {}), dict(efforts or {}))),
        chain(self, kind, models, efforts))[1])

    def run(replies, slug):
        resolved.clear()
        home, ep, status, events = _run(make_routine, scripted, replies, slug=slug)
        assert status == "ok" and len(resolved) >= 2
        assert all(asked == resolved[0] for asked in resolved), resolved
        assert all(c["schema"] == ep.calls[0]["schema"] for c in ep.calls)
        landed = [e["payload"]["kind"] for e in events if e["type"] == "assistant_action"]
        return home, resolved[0], ep.calls, landed

    _home, clean_asked, clean_calls, clean_landed = run([READ, finish()], "cleanr")
    home, asked, calls, landed = run([PROSE, READ, finish()], "tripr")
    assert len(_rows(home)) == 1
    assert asked == clean_asked and calls[0]["schema"] == clean_calls[0]["schema"]
    assert len(calls) == len(clean_calls) + 1
    assert landed == clean_landed == ["read_file", "finish"]


# ---- what a reader gets ----------------------------------------------------------------------

def test_the_row_is_read_by_cause_and_not_as_blocked_work(make_routine, scripted, tmp_path):
    """A wrong turn is re-driven and its run goes on, so its row belongs to the by-cause fold
    alone. That fold COUNTS rows, which is why no cooldown may thin them."""
    assert wrongturn.EVENT not in REPEAT_COOLDOWN_HOURS
    _run(make_routine, scripted, [PROSE, READ, finish()])
    with authed_client(make_test_server(tmp_path)) as client:
        blocked = client.get("/api/health/blocked?days=7").json()
        payload = client.get("/api/health/wrong-turns?days=7").json()
    assert not [r for r in blocked["rows"] if r["event"] == wrongturn.EVENT], blocked
    assert payload["total"] == 1
    [row] = payload["rows"]
    assert row["routines"] == {"wrongr": 1} and row["count"] == 1
    assert not row["cause"].startswith("turn "), "the turn number must be masked out"


def test_a_rejected_action_is_filed_with_its_own_rendering(make_routine, scripted):
    """The row outlives the transcript, so it says WHAT was rejected beside what the validator
    said of it — in keys the event's vocabulary declares, or a reader keyed on that list sees
    nothing."""
    home, _ep, _status, _events = _run(make_routine, scripted, [HALF_EDIT, READ, finish()])
    [row] = _rows(home)
    assert row["action_line"] == HALF_EDIT_LINE and row["detail"]
    assert set(row) - COMMON_KEYS <= set(EVENTS[wrongturn.EVENT].fields)
    assert "action_evidence" not in row, "this action fits the line whole"


def test_a_reply_that_is_no_action_carries_no_specimen(make_routine, scripted):
    """ABSENT rather than a null every reader has to special-case."""
    home, _ep, _status, _events = _run(make_routine, scripted, [PROSE, READ, finish()])
    [row] = _rows(home)
    assert "action_line" not in row
    assert wrongturn.specimen(None) is None and wrongturn.specimen(PROSE) is None


def test_a_specimen_is_the_engines_rendering_capped():
    """`canon` is a match target and stays whole; the cap belongs to the record that keeps it."""
    assert wrongturn.specimen(HALF_EDIT) == canon(HALF_EDIT) == HALF_EDIT_LINE
    long_action = {"kind": "util", "name": "code-search", "args": ["x" * 900]}
    assert len(canon(long_action)) > 200
    assert len(wrongturn.specimen(long_action)) == 200


def test_a_long_action_keeps_its_end_too_so_the_refusal_can_be_judged():
    """The evidence a refusal turns on is routinely PAST the 200-character cap — what an
    `ask_user` card is missing lives after its options — and the rejected attempt survives
    nowhere else, the transcript keeping only the corrected retry (F1090)."""
    # The refusal reads the QUESTION for a recommendation stem (`engine/asks/grammar`), and
    # `canon` renders an ask_user as `question=…` — so the evidence an auditor needs is the
    # END of the question, which is exactly what the 200-character head cannot reach.
    verdict = "Recommended: the first, because it is the only reversible one."
    long_action = {"kind": "ask_user", "question": "context. " * 180 + verdict,
                   "options": ["a", "b", "c"]}
    line, tail = wrongturn.specimen(long_action), wrongturn.evidence(long_action)
    whole = canon(long_action)
    assert len(line) == 200, "the LINE is a match target and must not widen"
    assert verdict not in line, "the premise of this item: the head cannot hold the evidence"
    assert tail and tail in whole and whole.endswith(tail)
    assert verdict in tail, "the row must show what the auditor has to judge"
    assert len(tail) <= commandscreen.TAIL_CAP


def test_the_filed_row_carries_the_evidence_not_just_the_helper(make_routine, scripted):
    """The point of the item is what an AUDITOR reads months later, so the field has to reach
    the row — a helper that computes it and a `record` that drops it would pass every unit
    assertion above and leave the row exactly as useless as before."""
    # The real specimen class: a card with options and NO recommendation line. The refusal
    # turns on what is (not) at the END of the question, which is why the 200-character head
    # can never settle it — an auditor reading the row sees a truncated preamble and cannot
    # tell whether the engine was right to refuse.
    tail = "So which of the three should the routine take?"
    refused = {"say": "Asking.", "kind": "ask_user",
               "question": "context. " * 180 + tail, "options": ["a", "b", "c"]}
    home, _ep, _status, _events = _run(make_routine, scripted, [refused, READ, finish()])
    [row] = _rows(home)
    assert row["reason"] == "schema_rejected" and "RECOMMEND" in row["detail"]
    assert tail not in row["action_line"], "the premise: the head cannot hold the end"
    assert tail in row["action_evidence"], "the row must show what was actually refused"
    assert set(row) - COMMON_KEYS <= set(EVENTS[wrongturn.EVENT].fields)


def test_an_action_the_line_already_holds_whole_carries_no_evidence_field():
    """ABSENT, not a duplicate of the line: a reader must be able to tell "nothing was cut"
    from "the end is this"."""
    assert wrongturn.evidence(HALF_EDIT) is None
    assert wrongturn.evidence(None) is None and wrongturn.evidence(PROSE) is None


def test_a_credential_in_the_rejected_action_is_screened_out():
    """Screened BEFORE it is capped, so a marker is never cut in half."""
    name, value = "EDU_PASSWORD", "synthetic-pw-7c41de90"
    secrets.set_secret(name, value)
    commandscreen.reset()
    try:
        line = wrongturn.specimen(
            {"kind": "util", "name": "web-request", "args": [f"https://u:{value}@h/x"]})
        assert value not in line, line
        assert redaction(name) in line, line
    finally:
        commandscreen.reset()
