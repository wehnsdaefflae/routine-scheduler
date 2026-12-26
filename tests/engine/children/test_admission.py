"""Whether a new child run may start: the allowance is one total for the whole run tree, and it is
checked and claimed in one step."""

from __future__ import annotations

import contextlib
import threading
from types import SimpleNamespace

from helpers import run_context
from rsched.engine.children import manager
from rsched.engine.loop.run_context import RunContext


def _ctx(make_routine, slug: str) -> RunContext:
    """A real root RunContext over a scaffolded routine: the tree's lock, counter and dirs."""
    return run_context(make_routine(slug), "20260708-070000")


def test_the_cap_refusal_says_the_budget_is_shared_by_the_whole_tree(make_routine):
    """`max_child_runs` is one cumulative total for the run TREE, and the refusal says so: a
    child that started nothing would otherwise read its siblings' spend as a fault in its
    own call."""
    ctx = _ctx(make_routine, "cap-refusal")
    ctx.budgets.max_child_runs = 8
    ctx.sub_counter[0] = 8

    mgr = manager.ChildRuns(SimpleNamespace(ctx=ctx))

    reason = mgr._cap_reason(noun="child run")
    assert reason and "exhausted" in reason
    assert "shared" in reason and "tree" in reason, (
        f"the refusal says only {reason!r} — a child that started nothing cannot tell that "
        f"its siblings spent the budget, so it reads a shared ceiling as its own failure")


def test_two_siblings_cannot_both_take_the_last_child(make_routine, monkeypatch):
    """Parallel children spend the tree's one allowance from their own threads, so judging
    and claiming happen under one lock. Forced here: both siblings are held together after
    judging their own call and before claiming a child, with one child left."""
    ctx = _ctx(make_routine, "lastchild")
    ctx.budgets.max_child_runs = 2
    ctx.sub_counter[0] = 1                       # one child left in the tree's allowance
    together = threading.Barrier(2, timeout=5)

    def model_reason(_self, _action) -> None:    # a valid call, after the other one's check
        with contextlib.suppress(threading.BrokenBarrierError):
            together.wait()

    monkeypatch.setattr(manager.ChildRuns, "_model_reason", model_reason)
    monkeypatch.setattr(manager, "build_child", lambda _ctx, _action, **kw: SimpleNamespace(
        n=kw.get("n"), label=kw.get("label"), workflow="general-task", note=""))
    monkeypatch.setattr(manager.ChildRuns, "_start", lambda _self, _sub: None)
    results: list[dict] = []

    def sibling() -> None:
        results.append(manager.ChildRuns(SimpleNamespace(ctx=ctx)).start_parallel({"prompt": "p"}))

    threads = [threading.Thread(target=sibling) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(bool(r.get("rejected")) for r in results) == [False, True]
    assert ctx.sub_counter[0] == 2
