"""What one `job` action does to the run's ledger and to the job that is open."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.engine.jobs import ledger, ops
from rsched.fleet import jobs


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    """A run that owes `alpha` and `beta`, over a store that also holds `later`, not due."""
    monkeypatch.setattr(ops, "enabled", lambda _ctx: True)
    jobs.save(tmp_path, {
        "version": 1, "deleted": [],
        "jobs": [{"id": jid, "title": jid, "brief": "b", "state": "active"}
                 for jid in ("alpha", "beta", "later")],
        "run": {"run_id": "r", "due": [{"id": "alpha"}, {"id": "beta"}], "done": {}}})
    return SimpleNamespace(routine=SimpleNamespace(dir=tmp_path, tz="Europe/Berlin"), run_id="r",
                           job_id="", job_dir=None)


def _do(ctx, verb, **fields):
    return ops.handle_job(SimpleNamespace(ctx=ctx), {"kind": "job", "verb": verb, **fields})


def _owed(ctx) -> list[str]:
    return [job["id"] for job in ledger.outstanding(jobs.load(ctx.routine.dir))]


def _run(ctx) -> dict:
    return jobs.load(ctx.routine.dir)["run"]


@pytest.mark.parametrize(("act", "outcome"), [
    (("update", {"state": "paused"}), "paused"), (("update", {"state": "done"}), "done"),
    (("delete", {}), "deleted")])
def test_only_a_due_job_is_settled_by_a_decision_about_it(ctx, act, outcome):
    """The run owes no checkpoint for a job it set aside for good, and the ledger names no job
    the run never owed."""
    verb, fields = act
    _do(ctx, verb, id="later", **fields)
    assert _run(ctx)["done"] == {} and _owed(ctx) == ["alpha", "beta"]
    _do(ctx, verb, id="alpha", **fields)
    assert _run(ctx)["done"] == {"alpha": outcome} and _owed(ctx) == ["beta"]


def test_opening_a_job_makes_it_owed_once(ctx):
    _do(ctx, "open", id="alpha")
    assert [d["id"] for d in _run(ctx)["due"]] == ["alpha", "beta"]
    ctx.job_id = ""
    _do(ctx, "open", id="later")
    assert [d["id"] for d in _run(ctx)["due"]] == ["alpha", "beta", "later"]


def test_opening_a_job_makes_its_workspace(ctx):
    """It becomes the working directory, where a command cannot start while it is missing."""
    _do(ctx, "open", id="alpha")
    assert ctx.job_dir == jobs.workspace(ctx.routine.dir, jobs.load(ctx.routine.dir)["jobs"][0])
    assert ctx.job_dir.is_dir()


@pytest.mark.parametrize(("change", "refused"), [
    ({"state": "paused"}, "checkpoint it before changing its state"),
    ({"path": "work/elsewhere"}, "checkpoint it before moving its workspace"),
    ({"title": "A new title"}, "")])
def test_an_open_job_keeps_its_state_and_its_workspace(ctx, change, refused):
    """Paused under the run it would end with no checkpoint, and moved it would leave the run in
    a directory that is the job's no more. Another job may change either way."""
    _do(ctx, "open", id="alpha")
    before = jobs.load(ctx.routine.dir)["jobs"][0]
    said = _do(ctx, "update", id="alpha", **change)
    assert refused in said.get("reason", "") and bool(said.get("rejected")) is bool(refused)
    if refused:
        assert jobs.load(ctx.routine.dir)["jobs"][0] == before
    assert not _do(ctx, "update", id="beta", **change).get("rejected")
