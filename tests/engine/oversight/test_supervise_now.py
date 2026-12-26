"""A person can send a supervisor to a run in flight, whether or not its ladder is on. One ask is
one rung, on record as that person's, over every later leg of the run (F750)."""

from __future__ import annotations

import json

import pytest

from ladder_fakes import LadderCtx, LadderLoop, LadderSub, LadderSubs, ladder_directive
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop import switches
from rsched.engine.oversight import ladder
from run_builders import mk_run


def _loop(ctx) -> LadderLoop:
    """One leg of the run, its supervisor ready to answer."""
    return LadderLoop(ctx, LadderSubs(LadderSub(summary=json.dumps(ladder_directive()))))


@pytest.fixture
def asked(tmp_path):
    """`asked(**ctx)`: a run with its ladder off, four turns in, whose control file holds a
    person's request."""
    def _asked(**kw):
        ctx = LadderCtx(tmp_path, turn=4, **kw)
        ctx.root_run_dir = tmp_path / "run"
        ctx.root_run_dir.mkdir()
        (ctx.root_run_dir / "control.json").write_text(
            json.dumps({"supervise_now": {"ts": "2026-10-25T03:00:00+02:00"}}), encoding="utf-8")
        return ctx
    return _asked


def test_an_ask_fires_one_rung_with_the_ladder_off_and_names_the_person(asked):
    """The interval is nowhere near due. A second boundary does not fire again."""
    ctx = asked()
    loop = _loop(ctx)
    ladder.at_boundary(loop)
    [sent] = [p for kind, p in ctx.transcript.events if kind == "oversight_dispatch"]
    assert sent["reason"] == switches.REQUESTED_BY_PERSON
    ctx.turn += 1
    ladder.at_boundary(loop)
    assert len(loop.children.calls) == 1


def test_a_resumed_leg_does_not_honour_the_ask_again(asked):
    """The control file is the web's, so the ask is still in it."""
    ctx = asked()
    legs = [_loop(ctx), _loop(ctx)]
    for leg in legs:
        switches.configure(leg)
        ladder.at_boundary(leg)
    assert [len(leg.children.calls) for leg in legs] == [1, 0]


def test_an_ask_does_not_get_round_the_missing_pattern(asked):
    """No uninstructed child holds authority over a run, whoever asked for it."""
    ctx = asked(library=False)
    loop = _loop(ctx)
    ladder.at_boundary(loop)
    assert ctx.transcript.kinds() == ["oversight_skipped"]
    assert not loop.children.calls


def test_a_run_nobody_asked_about_is_untouched(asked):
    """Every boundary of every run passes here."""
    ctx = asked()
    (ctx.root_run_dir / "control.json").unlink()
    loop = _loop(ctx)
    ladder.at_boundary(loop)
    assert ctx.transcript.kinds() == [] and not loop.children.calls


def test_the_console_files_the_ask_for_a_live_run_only(api_client, make_routine):
    """Beside the run, for its next turn boundary; a finished run has none."""
    client, tmp = api_client
    make_routine(slug="apir")
    run_dir = mk_run(tmp / "routines" / "apir", "20260709-110000", "running")
    rid = "apir:20260709-110000"
    body = client.post(f"/api/runs/{rid}/supervise").json()
    assert body["ok"] and "turn boundary" in body["supervise"]
    assert read_json(run_dir / "control.json")["supervise_now"]["ts"]
    atomic_write_json(run_dir / "status.json", {"run_id": rid, "state": "finished"})
    assert client.post(f"/api/runs/{rid}/supervise").status_code == 409
