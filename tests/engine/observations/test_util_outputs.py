"""Command output too large for its observation is saved in full to `.util_outputs/`, and the
observation that lost the rest carries the path. The store is the engine's: gitignored, pruned to
the newest runs and read-only to the run, and the next run's digest lists what is in it."""

from __future__ import annotations

import os
from types import SimpleNamespace

from rsched.engine.actions.executor import dispatch
from rsched.engine.observations import outputs
from rsched.engine.observations.render import format_observation
from rsched.engine.observations.truncation import OBS_CAP_CHARS
from rsched.engine.prompt.digest import state_digest
from rsched.permissions.grantpolicy import GrantPolicy
from util_output_ctx import output_ctx

BIG = "x" * (OBS_CAP_CHARS * 2)


def test_spill_keeps_only_what_the_observation_could_not_carry(make_routine):
    """It recovers a loss and is no mirror: what was carried whole is in the transcript already."""
    ctx = output_ctx(make_routine)
    assert outputs.spill(ctx, "echoer", "small", "", out_truncated=False,
                         err_truncated=False) is None
    assert not (ctx.routine.dir / outputs.OUTPUTS_DIR).exists()


def test_spill_writes_the_full_text_and_a_relative_pointer(make_routine):
    """Only the stream that was cut."""
    ctx = output_ctx(make_routine)
    pointer = outputs.spill(ctx, "page-fetch", BIG, "", out_truncated=True, err_truncated=False)
    assert pointer == {"stdout": f"{outputs.OUTPUTS_DIR}/20260726-120000/t7-page-fetch.out",
                       "stdout_chars": len(BIG)}
    assert "stderr" not in pointer
    saved = (ctx.routine.dir / pointer["stdout"]).read_text(encoding="utf-8")
    assert saved == BIG


def test_pointer_rides_the_observation_that_lost_the_middle(make_routine):
    """The path appears where it is needed, with the action that reads it; a call that lost nothing
    says nothing."""
    ctx = output_ctx(make_routine)
    pointer = outputs.spill(ctx, "page-fetch", BIG, "trace", out_truncated=True,
                            err_truncated=True)
    rendered = format_observation({"kind": "util", "name": "page-fetch", "exit": 0,
                                   "stdout": "head…tail", "stderr": "trace",
                                   "truncated": True, "full_output": pointer})
    assert "[full output]" in rendered
    assert pointer["stdout"] in rendered and pointer["stderr"] in rendered
    assert "read_file" in rendered and "instead of re-running the util" in rendered
    assert "[full output]" not in format_observation(
        {"kind": "util", "name": "echoer", "exit": 0, "stdout": "hi", "truncated": False})


def test_first_spill_gitignores_the_store(make_routine):
    """The run's end commits everything, and command output can carry tokens. The line is added once,
    beside the entries that were there."""
    ctx = output_ctx(make_routine)
    (ctx.routine.dir / ".gitignore").write_text("runs/\n", encoding="utf-8")
    outputs.spill(ctx, "echoer", BIG, "", out_truncated=True, err_truncated=False)
    lines = (ctx.routine.dir / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "runs/" in lines
    assert f"{outputs.OUTPUTS_DIR}/" in lines
    outputs.spill(ctx, "echoer", BIG, "", out_truncated=True, err_truncated=False)
    assert lines.count(f"{outputs.OUTPUTS_DIR}/") == 1


def test_a_child_run_cannot_overwrite_its_parents_spill(make_routine):
    """A child run's turns count from one again, so the key carries its path."""
    ctx = output_ctx(make_routine, turn=3)
    parent = outputs.spill(ctx, "echoer", BIG, "", out_truncated=True, err_truncated=False)
    ctx.run_dir = ctx.run_dir / "sub" / "2"
    ctx.run_dir.mkdir(parents=True)
    child = outputs.spill(ctx, "echoer", BIG + "!", "", out_truncated=True, err_truncated=False)
    assert child["stdout"] != parent["stdout"]
    assert "sub-2" in child["stdout"]
    assert (ctx.routine.dir / parent["stdout"]).read_text(encoding="utf-8") == BIG


def test_a_second_spill_under_the_same_turn_keeps_the_first(make_routine):
    """A person's slash command runs under the number of the turn before it, so the names meet. The
    earlier pointer must go on naming the output it was given for."""
    ctx = output_ctx(make_routine)
    model = outputs.spill(ctx, "page-fetch", BIG, "", out_truncated=True, err_truncated=False)
    user = outputs.spill(ctx, "page-fetch", BIG + "!", "", out_truncated=True,
                         err_truncated=False)
    assert user["stdout"] == f"{outputs.OUTPUTS_DIR}/20260726-120000/t7-page-fetch-2.out"
    assert (ctx.routine.dir / model["stdout"]).read_text(encoding="utf-8") == BIG
    assert (ctx.routine.dir / user["stdout"]).read_text(encoding="utf-8") == BIG + "!"


def test_retention_prunes_to_the_newest_runs(make_routine):
    ctx = output_ctx(make_routine)
    for i in range(outputs.KEEP_RUNS + 3):
        ctx.run_ts = f"20260726-1200{i:02d}"
        ctx.run_dir = ctx.routine.dir / "runs" / ctx.run_ts
        outputs.spill(ctx, "echoer", BIG, "", out_truncated=True, err_truncated=False)
    kept = sorted(p.name for p in (ctx.routine.dir / outputs.OUTPUTS_DIR).iterdir())
    assert len(kept) == outputs.KEEP_RUNS
    assert kept[-1] == "20260726-120007"
    assert "20260726-120000" not in kept


def test_the_store_is_read_only_for_the_run(make_routine):
    """It is the record of what a command returned."""
    ctx = output_ctx(make_routine)
    ctx.grants = GrantPolicy()
    pointer = outputs.spill(ctx, "echoer", BIG, "", out_truncated=True, err_truncated=False)
    obs = dispatch({"kind": "write_file", "path": pointer["stdout"], "content": "forged"}, ctx)
    assert "engine-owned and read-only" in obs["error"]
    assert (ctx.routine.dir / pointer["stdout"]).read_text(encoding="utf-8") == BIG
    edited = dispatch({"kind": "edit_file", "path": pointer["stdout"],
                       "anchor": "xxx", "replacement": "yyy"}, ctx)
    assert "engine-owned and read-only" in edited["error"]


def test_digest_carries_earlier_runs_spills(make_routine):
    """What an earlier run paid for has no other way into the prompt; an empty store has no section."""
    ctx = output_ctx(make_routine)
    assert outputs.digest(ctx.routine.dir) == ""
    assert outputs.OUTPUTS_DIR not in state_digest(ctx.routine.dir, [], [])
    outputs.spill(ctx, "page-fetch", BIG, "", out_truncated=True, err_truncated=False)
    digest = state_digest(ctx.routine.dir, [], [])
    assert f"{outputs.OUTPUTS_DIR}/20260726-120000/t7-page-fetch.out" in digest
    assert "rather than re-running the util" in digest


def test_digest_lists_the_newest_spills_first(make_routine):
    """By age and not by name, which would put turn 9 above turn 10."""
    ctx = output_ctx(make_routine)
    for turn in range(1, 13):
        ctx.turn = turn
        pointer = outputs.spill(ctx, "fetch", BIG, "", out_truncated=True, err_truncated=False)
        stamp = 1_700_000_000 + turn
        os.utime(ctx.routine.dir / pointer["stdout"], (stamp, stamp))
    shown = [ln.split("/")[-1].split(" ")[0]
             for ln in outputs.digest(ctx.routine.dir).splitlines() if ln.startswith("- ")]
    assert shown == [f"t{t}-fetch.out" for t in range(12, 4, -1)]


def test_spill_never_raises(tmp_path):
    """The shortened observation still carries what it could."""
    bogus = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path / "gone" / "\0bad"),
                            run_ts="t", turn=1, run_dir=tmp_path, root_run_dir=tmp_path)
    outputs.spill(bogus, "echoer", BIG, "", out_truncated=True, err_truncated=False)
    blocked = tmp_path / "blocked"
    (blocked / outputs.OUTPUTS_DIR / "t" / "t1-echoer.out").mkdir(parents=True)
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=blocked), run_ts="t", turn=1,
                          run_dir=blocked, root_run_dir=blocked)
    outputs.spill(ctx, "echoer", BIG, "", out_truncated=True, err_truncated=False)
