"""F750: a person must be able to start a supervisory run by hand WHILE the run it would
supervise is live — the whole point of a supervisor is to act on a run in flight.
"""

import json
from pathlib import Path

from ladder_fakes import _Ctx, _directive, _Loop, _Sub, _Subs
from rsched.engine.loop import switches
from rsched.engine.oversight import ladder


def _request(run_dir: Path, **extra) -> None:
    """What the web layer writes when a person presses 'supervise now' on a live run."""
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "control.json").write_text(
        json.dumps({"supervise_now": {"ts": "2026-10-25T03:00:00+02:00", **extra}}),
        encoding="utf-8")


def test_a_person_can_ask_a_live_run_for_a_rung_while_the_ladder_is_off(tmp_path):
    """Property 1. The ladder ships disabled, so a request that needed `enabled` would be a
    door the operator cannot open on the run he is actually watching.
    """
    ctx = _Ctx(tmp_path, turn=4)              # interval nowhere near due, ladder off
    ctx.root_run_dir = tmp_path / "run"
    _request(ctx.root_run_dir)
    loop = _Loop(ctx, _Subs(_Sub(summary=json.dumps(_directive()))))

    ladder.at_boundary(loop)

    assert "oversight_dispatch" in ctx.transcript.kinds(), (
        "a human request must fire a rung even with ladder.enabled false: "
        f"{ctx.transcript.kinds()}")
    assert loop.children.calls, "no supervisory child was started"
    assert loop.children.calls[0]["action"]["workflow"] == ladder.SUPERVISOR_WORKFLOW


def test_the_request_names_the_person_as_the_reason_so_a_reader_can_tell_who_asked(tmp_path):
    """A rung the operator asked for and a rung the interval produced are different events for
    whoever reads the transcript later: the reason is the only thing that says which.
    """
    ctx = _Ctx(tmp_path, turn=4)
    ctx.root_run_dir = tmp_path / "run"
    _request(ctx.root_run_dir)
    loop = _Loop(ctx, _Subs(_Sub(summary=json.dumps(_directive()))))

    ladder.at_boundary(loop)

    dispatch = [p for k, p in ctx.transcript.events if k == "oversight_dispatch"]
    assert dispatch, ctx.transcript.kinds()
    assert dispatch[0]["reason"] == switches.REQUESTED_BY_PERSON, dispatch[0]


def test_one_ask_is_one_rung(tmp_path):
    """Property 2. A request consumed once — the second boundary must not fire again, or a
    single click becomes a rung on every turn for the rest of the run.
    """
    ctx = _Ctx(tmp_path, turn=4)
    ctx.root_run_dir = tmp_path / "run"
    _request(ctx.root_run_dir)
    loop = _Loop(ctx, _Subs(_Sub(summary=json.dumps(_directive()))))

    ladder.at_boundary(loop)
    first = len(loop.children.calls)
    ctx.turn += 1
    ladder.at_boundary(loop)

    assert first == 1, "the first boundary must fire exactly one rung"
    assert len(loop.children.calls) == 1, (
        "the request was honoured twice — one ask must be one rung")


def test_an_ask_an_earlier_leg_honoured_is_not_honoured_again_on_resume(tmp_path):
    """control.json is web-owned, so the honoured ask is still in it when the run resumes. The
    applied ledger is what carries the edge across legs — for this signal as for the others —
    or every later leg of the run would open with a rung nobody asked for.
    """
    from rsched.engine.loop import switches

    ctx = _Ctx(tmp_path, turn=4)
    ctx.root_run_dir = tmp_path / "run"
    _request(ctx.root_run_dir)
    first = _Loop(ctx, _Subs(_Sub(summary=json.dumps(_directive()))))
    switches.configure(first)
    ladder.at_boundary(first)
    assert len(first.children.calls) == 1

    resumed = _Loop(ctx, _Subs(_Sub(summary=json.dumps(_directive()))))
    switches.configure(resumed)          # what constructing the resumed leg's loop does
    ladder.at_boundary(resumed)

    assert not resumed.children.calls, "a resumed leg honoured an ask an earlier leg had consumed"


def test_a_missing_supervisor_pattern_still_skips_and_says_so(tmp_path):
    """Property 3. The hard skip (operator, 2026-10-02) is not weakened by the new door: a
    generic child holding authority over a run is the worst outcome in the design.
    """
    ctx = _Ctx(tmp_path, turn=4, library=False)
    ctx.root_run_dir = tmp_path / "run"
    _request(ctx.root_run_dir)
    loop = _Loop(ctx, _Subs(_Sub(summary=json.dumps(_directive()))))

    ladder.at_boundary(loop)

    skipped = [p for k, p in ctx.transcript.events if k == "oversight_skipped"]
    assert skipped, ctx.transcript.kinds()
    assert not loop.children.calls, "no child may start without the supervisor pattern"


def test_a_live_run_can_be_asked_for_a_supervisory_rung(api_client, make_routine):
    """THE WEB DOOR, end to end. The endpoint lives here rather than in `tests/web/test_api.py`
    because that file is 3,011 lines against the repo's 350-line bar and may only shrink; the
    item's own tests are the right home for it anyway.
    """
    from rsched.core.paths import atomic_write_json, read_json
    from run_builders import mk_run

    c, tmp = api_client
    make_routine(slug="apir")
    run_dir = mk_run(tmp / "routines" / "apir", "20260709-110000", "running")
    rid = "apir:20260709-110000"

    body = c.post(f"/api/runs/{rid}/supervise").json()
    assert body["ok"] and "turn boundary" in body["supervise"], body
    ask = read_json(run_dir / "control.json")["supervise_now"]
    assert isinstance(ask, dict) and ask.get("ts"), ask

    atomic_write_json(run_dir / "status.json", {"run_id": rid, "state": "finished"})
    assert c.post(f"/api/runs/{rid}/supervise").status_code == 409


def test_a_run_with_no_request_is_untouched(tmp_path):
    """The read must be cheap and silent: every turn boundary of every run passes through it,
    and a run nobody asked about must behave exactly as before.
    """
    ctx = _Ctx(tmp_path, turn=4)
    ctx.root_run_dir = tmp_path / "run"
    (ctx.root_run_dir).mkdir(parents=True, exist_ok=True)
    loop = _Loop(ctx, _Subs(_Sub(summary=json.dumps(_directive()))))

    ladder.at_boundary(loop)

    assert ctx.transcript.kinds() == [], ctx.transcript.kinds()
    assert not loop.children.calls
