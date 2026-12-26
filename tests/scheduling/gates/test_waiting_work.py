"""The work the gate knows of without asking a check: a message in the inbox, an answer to a
question still open, and a job due by its own clock.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from rsched.config import RoutineConfig, ServerConfig
from rsched.core.paths import atomic_write_json
from rsched.fleet import jobs
from rsched.scheduling.gates import builtin, prepare


def _gate_sees_freight(d: Path) -> bool:
    """What `prepare.child_main` decides for an inbox-mode gate on this directory."""
    cfg = RoutineConfig(slug="routine", dir=d)
    server = ServerConfig(routines_home=d.parent)
    out = io.StringIO()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("sys.stdin", io.StringIO(json.dumps({
            "routine": cfg.model_dump(mode="json"), "server": server.model_dump(mode="json"),
            "mode": "inbox"})))
        mp.setattr("sys.stdout", out)
        prepare.child_main()
    return json.loads(out.getvalue())["decision"] == "run"


def test_the_gates_inbox_check_counts_messages_only(tmp_path):
    """Nothing but the one writer's `msg-*.json`: an answer starts no run, and a file still being
    written is not a message yet. One that cannot be parsed counts, because it may be work."""
    d = tmp_path / "routine"
    (d / "inbox").mkdir(parents=True)
    assert not _gate_sees_freight(d)
    (d / "inbox" / "answer-q-1.json").write_text("{}")
    (d / "inbox" / ".msg-20260922T101010-ab.json.9f.tmp").write_text("{")
    assert not _gate_sees_freight(d)
    (d / "inbox" / "msg-rep-R1.json").write_text("{")
    assert _gate_sees_freight(d)


def test_a_stray_answer_whose_question_is_gone_is_not_work(tmp_path):
    (tmp_path / "inbox").mkdir()
    atomic_write_json(tmp_path / "inbox" / "answer-q-1.json", {"qid": "q-1", "text": "x"})
    assert not builtin.pending_answers(tmp_path)
    (tmp_path / "questions" / "pending").mkdir(parents=True)
    atomic_write_json(tmp_path / "questions" / "pending" / "q-1.json", {"question": "?"})
    assert builtin.pending_answers(tmp_path)


def test_a_job_is_due_by_its_clock_only_where_the_routine_keeps_jobs(tmp_path):
    cfg = RoutineConfig.model_validate({
        "name": "r", "slug": "r", "dir": str(tmp_path), "capabilities": {"jobs": "on"},
        "run_gate": {"enabled": True, "checks": [{"kind": "weekdays", "days": [0], "job": "a"}]}})
    assert builtin.keeps_jobs(cfg)
    assert not builtin.keeps_jobs(cfg.model_copy(update={"capabilities": {}}))
    assert builtin.jobs_clock_reason(cfg) == ""
    (tmp_path / "state").mkdir()
    jobs.save(tmp_path, {"version": 1, "deleted": [], "run": {}, "jobs": [
        {"id": "a", "title": "A", "brief": "b", "state": "active",
         "carry": "deferred by r:1: later"}]})
    assert builtin.jobs_clock_reason(cfg) == (
        "job(s) due by their own clock: a (carried over: deferred by r:1: later)")
