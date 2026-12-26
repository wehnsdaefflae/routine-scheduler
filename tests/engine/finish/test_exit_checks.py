"""A stage's declared outputs are checked against the filesystem and the run's own file record before
any model judges the claim that rests on them. A check that cannot run knows nothing and refutes
nothing; a binding one has the last word."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from helpers import run_context, server_config
from rsched.engine.assists.state import AssistState
from rsched.engine.finish import exitchecks, gate, verifier
from rsched.engine.goals import goals
from rsched.engine.reminders.layer import ReminderState
from rsched.runs import finishline
from rsched.runs.transcript import read_events
from scripted_endpoint import NULL_VERDICT


def _stage(routine_dir, name: str, outputs: str) -> None:
    """Write `stages/<name>.md` with an `outputs:` frontmatter block."""
    stages = routine_dir / "stages"
    stages.mkdir(exist_ok=True)
    (stages / f"{name}.md").write_text(
        f"---\n{outputs}---\n\n# Step: {name} — a stage\n", encoding="utf-8")


def _ctx(routine_dir, tmp_path, ts: str = "20260101-000000"):
    return run_context(routine_dir, ts,
                       server=server_config(libraries_home=tmp_path / "libraries"))


def _claim(stage: str, cid: str = "d1"):
    return {"id": cid, "text": "the page is published", "stage": stage}


def _loop(ctx, **over):
    """The loop the finish path reads — every attribute it touches, in ONE place.

    `getattr` with defaults is not used inside the gate (a missing attribute would silently
    disable a guard), so a stand-in missing a field fails loudly; keeping the list here means
    a rung that starts reading another field is fixed once.
    """
    fields = {"ctx": ctx, "messages": [], "_challenged": set(), "executed_actions": 3,
              "executed_kinds": {"util"}, "_finish_reserved": False,
              "reminders": ReminderState(), "leg_after_authored": False, "final_summary": "",
              "revise_leg": False, "assists": AssistState(),
              "_finish_run": lambda *a, **k: "finished"}
    return SimpleNamespace(**(fields | over))


# ---- the frontmatter declaration -----------------------------------------------------------


def test_a_stage_declares_its_outputs_in_frontmatter(make_routine):
    d = make_routine(slug="exitchecks-decl")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n")
    assert exitchecks.declared(d, "publish") == [
        {"path": "state/signal.json", "check": "written_this_run"}]


def test_a_stage_with_no_module_or_no_outputs_declares_nothing(make_routine):
    d = make_routine(slug="exitchecks-none")
    assert exitchecks.declared(d, "nosuchstage") == []
    _stage(d, "plain", "title: a stage with other frontmatter\n")
    assert exitchecks.declared(d, "plain") == []
    assert exitchecks.declared(d, "") == []


def test_broken_frontmatter_declares_nothing_rather_than_raising(make_routine):
    """A hand-edited stage module with invalid YAML costs a run nothing — the lenient parser
    (`frontmatter.parse_lenient`) is the one every user-editable file is read with."""
    d = make_routine(slug="exitchecks-broken")
    stages = d / "stages"
    stages.mkdir(exist_ok=True)
    (stages / "bad.md").write_text("---\noutputs: [unclosed\n---\n\n# Step: bad\n",
                                   encoding="utf-8")
    assert exitchecks.declared(d, "bad") == []


# ---- written_this_run ----------------------------------------------------------------------


_WRITTEN = "outputs:\n  - path: state/a.json\n    check: written_this_run\n"


@pytest.mark.parametrize(("write", "met"), [
    pytest.param(None, False, id="never-written"),
    pytest.param({"path": "state/a.json", "bytes": 12}, True, id="written"),
    pytest.param({"path": "{own}/state/a.json", "bytes": 4}, True, id="recorded-absolutely"),
    pytest.param({"path": "state/a.json", "error": "denied"}, False, id="a-failed-write"),
    pytest.param({"path": "state/a.json.bak", "bytes": 3}, False, id="a-longer-path"),
])
def test_a_declared_file_is_met_only_by_this_runs_own_write_of_it(make_routine, tmp_path, write,
                                                                  met):
    """Read from the run's file record, the engine's own account rather than a stat; the
    declaration matches exactly or as a path TAIL, never as a prefix."""
    d = make_routine(slug="exitchecks-written")
    _stage(d, "publish", _WRITTEN)
    ctx = _ctx(d, tmp_path)
    if write:
        ctx.transcript.event("observation", {
            "kind": "write_file", **write, "path": write["path"].format(own=d)}, turn=1)
    got = exitchecks.failures(ctx, [_claim("publish")])
    assert [g["id"] for g in got] == ([] if met else ["d1"])
    if got:
        assert "state/a.json" in got[0]["evidence"] and got[0]["binding"] is False


# ---- state ---------------------------------------------------------------------------------


def test_a_state_check_reads_the_key_and_its_value(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-state")
    _stage(d, "record", "outputs:\n  - path: state/x.json\n    check: state\n"
                        "    key: phase\n    equals: done\n")
    (d / "state").mkdir(exist_ok=True)
    ctx = _ctx(d, tmp_path)
    (d / "state" / "x.json").write_text(json.dumps({"phase": "half"}), encoding="utf-8")
    got = exitchecks.failures(ctx, [_claim("record")])
    assert len(got) == 1 and "'half'" in got[0]["evidence"]
    (d / "state" / "x.json").write_text(json.dumps({"phase": "done"}), encoding="utf-8")
    assert exitchecks.failures(ctx, [_claim("record")]) == []


def test_equals_today_compares_against_the_run_date(make_routine, tmp_path):
    """The claim recipes write as prose ("dated TODAY is the proof it ran") as a check."""
    d = make_routine(slug="exitchecks-today")
    _stage(d, "record", "outputs:\n  - path: state/x.json\n    check: state\n"
                        "    key: generated\n    equals: today\n")
    (d / "state").mkdir(exist_ok=True)
    ctx = _ctx(d, tmp_path)
    (d / "state" / "x.json").write_text(json.dumps({"generated": "2001-01-01"}),
                                        encoding="utf-8")
    assert len(exitchecks.failures(ctx, [_claim("record")])) == 1
    today = finishline.today().isoformat()
    (d / "state" / "x.json").write_text(json.dumps({"generated": f"{today}T09:00:00+02:00"}),
                                        encoding="utf-8")
    assert exitchecks.failures(ctx, [_claim("record")]) == []


def test_a_missing_or_unparseable_state_file_refutes_the_claim(make_routine, tmp_path):
    """Unlike an unreadable DECLARATION, a state file that is absent or not JSON is a KNOWN
    negative — the outcome it was supposed to prove is not there."""
    d = make_routine(slug="exitchecks-badstate")
    _stage(d, "record", "outputs:\n  - path: state/x.json\n    check: state\n    key: phase\n")
    (d / "state").mkdir(exist_ok=True)
    ctx = _ctx(d, tmp_path)
    assert "does not exist" in exitchecks.failures(ctx, [_claim("record")])[0]["evidence"]
    (d / "state" / "x.json").write_text("not json at all", encoding="utf-8")
    assert "readable JSON" in exitchecks.failures(ctx, [_claim("record")])[0]["evidence"]


# ---- script --------------------------------------------------------------------------------


@pytest.mark.parametrize(("body", "evidence"), [
    ("import sys\nsys.stderr.write('the page is not published\\n')\nsys.exit(1)\n", ["exited 1"]),
    ('print("ok")\n', []),
], ids=["exits-1", "exits-0"])
def test_a_check_script_decides_by_its_exit(make_routine, tmp_path, body, evidence):
    d = make_routine(slug="exitchecks-script")
    _stage(d, "verify", "outputs:\n  - check: script\n    name: check_verify\n")
    (d / "scripts").mkdir(exist_ok=True)
    (d / "scripts" / "check_verify.py").write_text(
        f'"""check_verify — read the page.\n\nusage: check_verify\n"""\n{body}', encoding="utf-8")
    got = exitchecks.failures(_ctx(d, tmp_path), [_claim("verify")])
    assert len(got) == len(evidence)
    assert all(want in g["evidence"] for want, g in zip(evidence, got, strict=True))


def test_a_named_script_that_does_not_exist_refutes_nothing(make_routine, tmp_path):
    """THE ONE RULE: a check that cannot run KNOWS nothing, so the claim goes to the judge as
    before. A wrong objection teaches a run to dismiss the gate."""
    d = make_routine(slug="exitchecks-noscript")
    _stage(d, "verify", "outputs:\n  - check: script\n    name: not_there\n")
    assert exitchecks.failures(_ctx(d, tmp_path), [_claim("verify")]) == []


# ---- the one rule, and binding --------------------------------------------------------------


def test_an_unknown_check_kind_refutes_nothing(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-unknown")
    _stage(d, "publish", "outputs:\n  - path: state/x.json\n    check: telepathy\n")
    assert exitchecks.failures(_ctx(d, tmp_path), [_claim("publish")]) == []


def test_a_claim_whose_line_names_no_stage_is_never_checked(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-nostage")
    _stage(d, "publish", "outputs:\n  - path: state/x.json\n    check: written_this_run\n")
    assert exitchecks.failures(_ctx(d, tmp_path), [_claim("")]) == []


def test_every_failed_check_of_one_claim_is_reported_together(make_routine, tmp_path):
    """One objection per claim naming both failures: a run fixing one and leaving the other
    would otherwise meet the same objection twice, and it has one challenge per line."""
    d = make_routine(slug="exitchecks-both")
    _stage(d, "publish", "outputs:\n  - path: state/a.json\n    check: written_this_run\n"
                         "  - path: state/b.json\n    check: written_this_run\n")
    got = exitchecks.failures(_ctx(d, tmp_path), [_claim("publish")])
    assert len(got) == 1
    assert "state/a.json" in got[0]["evidence"] and "state/b.json" in got[0]["evidence"]


def test_binding_is_carried_from_the_declaration(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-binding")
    _stage(d, "publish", "outputs:\n  - path: state/a.json\n    check: written_this_run\n"
                         "    binding: true\n")
    assert exitchecks.failures(_ctx(d, tmp_path), [_claim("publish")])[0]["binding"] is True


def test_the_challenge_message_names_the_check_and_the_binding_consequence():
    plain = exitchecks.challenge_message(
        [{"id": "d1", "text": "the page is published", "evidence": "no write", "binding": False}])
    assert "d1" in plain and "no write" in plain and "BINDING" not in plain
    assert "outputs:" in plain      # how to fix a stale DECLARATION, not only a missing output
    bound = exitchecks.challenge_message(
        [{"id": "d2", "text": "x", "evidence": "no write", "binding": True}])
    assert "BINDING" in bound


# ---- the finish path ------------------------------------------------------------------------


def test_the_sensors_run_before_the_verifier_and_without_a_model_call(make_routine, tmp_path,
                                                                     monkeypatch):
    """A `met` line whose declared output is missing is challenged off the filesystem, so the judge
    is never called for it."""
    d = make_routine(slug="exitchecks-rung")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n")
    (d / "main.md").write_text(
        "# Task\n\n## Done when\n\n- d1 · publish — the page is published and read back\n",
        encoding="utf-8")
    called: list[int] = []
    monkeypatch.setattr(verifier, "refuted", lambda *a, **k: called.append(1) or [])
    ctx = _ctx(d, tmp_path)
    loop = _loop(ctx)
    # the verdict a real routine finish carries: the gate's own `recipe_verdict` rung would
    # otherwise defer first, and this test is about the sensors underneath it
    action = {"kind": "finish", "status": "ok",
              "summary": f"Published it.\n{NULL_VERDICT}",
              "accounting": ["d1 met: the page is live"]}
    assert gate.check_finish(loop, action, ctx) is None   # deferred
    assert called == []                                         # the judge was never asked
    assert "state/signal.json" in loop.messages[-1]["content"]


def test_a_binding_check_turns_a_reasserted_met_into_unmet(make_routine, tmp_path, monkeypatch):
    """The one power a sensor has that the judge does not. The judge keeps the last word
    because it reads a tail and can be wrong about work it cannot see; a binding check read the
    filesystem, so a re-asserted `met` over it is recorded `unmet (check failed)`.
    """
    d = make_routine(slug="exitchecks-bound")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n"
                         "    binding: true\n")
    (d / "main.md").write_text(
        "# Task\n\n## Done when\n\n- d1 · publish — the page is published and read back\n",
        encoding="utf-8")
    monkeypatch.setattr(verifier, "refuted", lambda *a, **k: [])
    monkeypatch.setattr(goals, "stamp", lambda *a, **k: False)
    ctx = _ctx(d, tmp_path)
    loop = _loop(ctx, _challenged={"d1"})
    # the verdict a real routine finish carries: the gate's own `recipe_verdict` rung would
    # otherwise defer first, and this test is about the sensors underneath it
    action = {"kind": "finish", "status": "ok",
              "summary": f"Published it.\n{NULL_VERDICT}",
              "accounting": ["d1 met: the page is live"]}
    # already challenged once, so the finish STANDS — and the line is recorded unmet
    assert gate.check_finish(loop, action, ctx) == "finished"
    events, _ = read_events(ctx.run_dir / "transcript.jsonl")
    stopping = [e for e in events if e.get("type") == "stopping_update"]
    assert stopping and stopping[-1]["payload"]["judged"]["d1"] == "unmet"
