"""D265 — a stage's declared outputs are checked deterministically before the LLM verifier."""

from __future__ import annotations

import json
from types import SimpleNamespace

from helpers import run_context, server_config
from rsched.engine.finish import exitchecks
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
              "reminder_asked_back": False, "leg_after_authored": False, "final_summary": "",
              "revise_leg": False, "assists": [], "assists_fired": set(),
              "assist_finish_deferred": False, "assist_owed": [], "assist_undo_found": False,
              "assist_undo_points": [], "assist_user_replies": [],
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
    (`library_docs.parse_lenient`) is the one every user-editable file is read with."""
    d = make_routine(slug="exitchecks-broken")
    stages = d / "stages"
    stages.mkdir(exist_ok=True)
    (stages / "bad.md").write_text("---\noutputs: [unclosed\n---\n\n# Step: bad\n",
                                   encoding="utf-8")
    assert exitchecks.declared(d, "bad") == []


# ---- written_this_run ----------------------------------------------------------------------


def test_a_declared_file_the_run_never_wrote_refutes_the_claim(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-unwritten")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n")
    ctx = _ctx(d, tmp_path)
    got = exitchecks.failures(ctx, [_claim("publish")])
    assert [g["id"] for g in got] == ["d1"]
    assert "state/signal.json" in got[0]["evidence"]
    assert got[0]["binding"] is False


def test_a_write_this_run_satisfies_the_check(make_routine, tmp_path):
    """Read from the run's own file record (`readmodels/fileactivity`), which is derived from
    the transcript's write OBSERVATIONS — so this is the engine's own account, not a stat()."""
    d = make_routine(slug="exitchecks-written")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n")
    ctx = _ctx(d, tmp_path)
    ctx.transcript.event("observation", {"kind": "write_file", "path": "state/signal.json",
                                         "bytes": 12}, turn=1)
    assert exitchecks.failures(ctx, [_claim("publish")]) == []


def test_a_failed_write_does_not_satisfy_the_check(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-failed-write")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n")
    ctx = _ctx(d, tmp_path)
    ctx.transcript.event("observation", {"kind": "write_file", "path": "state/signal.json",
                                         "error": "denied"}, turn=1)
    assert len(exitchecks.failures(ctx, [_claim("publish")])) == 1


def test_a_write_to_a_longer_path_does_not_satisfy_a_declared_one(make_routine, tmp_path):
    """`state/a.json` must not be met by a write to `state/a.json.bak`: the declaration is
    matched exactly or as a path TAIL, never as a prefix."""
    d = make_routine(slug="exitchecks-prefix")
    _stage(d, "publish", "outputs:\n  - path: state/a.json\n    check: written_this_run\n")
    ctx = _ctx(d, tmp_path)
    ctx.transcript.event("observation", {"kind": "write_file", "path": "state/a.json.bak",
                                         "bytes": 3}, turn=1)
    assert len(exitchecks.failures(ctx, [_claim("publish")])) == 1


def test_an_absolute_recorded_path_satisfies_a_relative_declaration(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-abs")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n")
    ctx = _ctx(d, tmp_path)
    ctx.transcript.event("observation", {"kind": "write_file", "bytes": 4,
                                         "path": str(d / "state" / "signal.json")}, turn=1)
    assert exitchecks.failures(ctx, [_claim("publish")]) == []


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
    from rsched.runs import finishline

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


def test_a_check_script_that_exits_nonzero_refutes_the_claim(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-script")
    _stage(d, "verify", "outputs:\n  - check: script\n    name: check_verify\n")
    scripts_dir = d / "scripts"
    scripts_dir.mkdir(exist_ok=True)
    (scripts_dir / "check_verify.py").write_text(
        '"""check_verify — fail on purpose.\n\nusage: check_verify\n"""\n'
        "import sys\nsys.stderr.write('the page is not published\\n')\nsys.exit(1)\n",
        encoding="utf-8")
    ctx = _ctx(d, tmp_path)
    got = exitchecks.failures(ctx, [_claim("verify")])
    assert len(got) == 1 and "exited 1" in got[0]["evidence"]


def test_a_check_script_that_exits_zero_satisfies_the_claim(make_routine, tmp_path):
    d = make_routine(slug="exitchecks-script-ok")
    _stage(d, "verify", "outputs:\n  - check: script\n    name: check_verify\n")
    scripts_dir = d / "scripts"
    scripts_dir.mkdir(exist_ok=True)
    (scripts_dir / "check_verify.py").write_text(
        '"""check_verify — pass.\n\nusage: check_verify\n"""\nprint("ok")\n', encoding="utf-8")
    ctx = _ctx(d, tmp_path)
    assert exitchecks.failures(ctx, [_claim("verify")]) == []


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
    """The whole point of D265: a `met` line whose declared output is missing is challenged
    deterministically, so the judge is never called for it.
    """
    from rsched.engine.finish import finishgate, verifier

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
    assert finishgate.check_finish(loop, action, ctx) is None   # deferred
    assert called == []                                         # the judge was never asked
    assert "state/signal.json" in loop.messages[-1]["content"]


def test_the_sensor_rung_is_declared_in_the_ladder():
    """Its own rung, asked before the judge's: the console and `measures/frictions.py` read the
    deferral key off this declaration, so a rung that defers under a key the ladder does not
    carry is counted as the fabrication rung instead of itself.
    """
    from rsched.engine.finish import finish_rungs

    keys = list(finish_rungs.RUNG_KEYS)
    assert keys.index("checks_failed") < keys.index("claims_unsupported")
    assert finish_rungs.RUNG_BY_KEY["checks_failed"].once is True


def test_a_binding_check_turns_a_reasserted_met_into_unmet(make_routine, tmp_path, monkeypatch):
    """The one power a sensor has that the judge does not. The judge keeps the last word
    because it reads a tail and can be wrong about work it cannot see; a binding check read the
    filesystem, so a re-asserted `met` over it is recorded `unmet (check failed)`.
    """
    from rsched.engine.finish import finishgate, verifier
    from rsched.engine.goals import goals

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
    assert finishgate.check_finish(loop, action, ctx) == "finished"
    events, _ = read_events(ctx.run_dir / "transcript.jsonl")
    stopping = [e for e in events if e.get("type") == "stopping_update"]
    assert stopping and stopping[-1]["payload"]["judged"]["d1"] == "unmet"
