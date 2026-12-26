"""The run-tree hook rig: a parent loop and a child run context sharing one hook store, for
the tests that watch a child's lifecycle reach its parent."""

from __future__ import annotations

from types import SimpleNamespace

TS = "20261019-010000"


def child_ctx(parent_ctx, *, n: int, label: str, depth: int = 1):
    """A child's RunContext as `children/build._sub_routine` builds one: its routine dir IS its
    `sub/<n>/` run dir, which is why the inbox machinery addresses it at all.
    """
    import copy

    sub_dir = parent_ctx.run_dir / "sub" / str(n)
    sub_dir.mkdir(parents=True, exist_ok=True)
    cfg = copy.copy(parent_ctx.routine)
    cfg.dir = sub_dir
    from rsched.engine.budgets.ledger import Budgets
    from rsched.runs.transcript import Transcript
    return SimpleNamespace(
        routine=cfg, server=parent_ctx.server, run_dir=sub_dir, depth=depth, sub_n=n,
        sub_label=label, run_id=f"{parent_ctx.run_id}#sub{n}", run_ts=parent_ctx.run_ts,
        turn=3, user_replies=0, interventions=0, reports_open=0,
        transcript=Transcript(sub_dir / "transcript.jsonl"),
        budgets=Budgets.from_config(cfg.budgets),
        write_status=lambda: None)


def tree_loop(ctx, *, subs=()):
    """The parts of an EngineLoop these paths touch — nothing more, so the test cannot pass
    by accident on a loop attribute the engine does not actually set."""
    return SimpleNamespace(
        ctx=ctx, messages=[], consumed_dir=ctx.run_dir / "consumed",
        executed_actions=0,
        children=SimpleNamespace(children={s.n: s for s in subs}))


def tree_sub(n: int, label: str, ctx, *, done: bool = False):
    import threading

    ev = threading.Event()
    if done:
        ev.set()
    return SimpleNamespace(n=n, label=label, ctx=ctx, done=ev)


# The names these builders had; an importer still using one moves to the name on the right.
_child_ctx = child_ctx
_loop = tree_loop
_sub = tree_sub
