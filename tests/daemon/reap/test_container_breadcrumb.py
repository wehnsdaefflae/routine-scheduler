"""The orphan breadcrumb: an orphaned run says WHETHER its process tree was replaced (R2928)."""

from __future__ import annotations

import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from rsched.core.pidident import started_at
from rsched.daemon.reap import orphan_cause
from rsched.runs.registry import RunInfo

BOOT = datetime(2026, 10, 26, 16, 0, 0).astimezone()


@pytest.fixture
def pid1(monkeypatch):
    """Set when this container's init started — None for a /proc that will not answer."""
    def _set(started: datetime | None) -> None:
        def answer(pid):
            assert pid == 1, "the container's init is the only process that answers this"
            return started.timestamp() if started else None
        monkeypatch.setattr(orphan_cause, "started_at", answer)
    return _set


def _run(updated: str = "") -> RunInfo:
    return RunInfo(run_id="r:20261026-160000", ts="20261026-160000", dir=Path("/nowhere"),
                   updated=updated)


def test_a_process_start_time_is_read_through_a_comm_containing_spaces(tmp_path):
    """The real pid 1 may be `docker-init -- docker-entrypoint.sh`: a space or a parenthesis in
    the comm must not shift the fields the start time is read from."""
    odd = tmp_path / "a) b (c"
    shutil.copy(shutil.which("sleep"), odd)
    odd.chmod(0o755)
    before = time.time()
    proc = subprocess.Popen([str(odd), "30"])
    try:
        assert started_at(proc.pid) == pytest.approx(before, abs=5)
    finally:
        proc.kill()
        proc.wait()


def test_pid1s_start_is_an_aware_moment(pid1):
    pid1(BOOT + timedelta(seconds=600))
    assert orphan_cause.pid1_started() == BOOT + timedelta(seconds=600)


def test_a_container_recreated_under_the_run_is_named_with_both_timestamps(pid1):
    """The measured case: pid 1 is YOUNGER than the run's last sign of life."""
    pid1(BOOT + timedelta(minutes=23, seconds=11))                      # 16:23:11
    last_turn = BOOT + timedelta(minutes=22, seconds=17)                # 16:22:17
    cause, sentence = orphan_cause.infer(last_turn)
    assert cause == "container_recreated"
    assert "CONTAINER was recreated" in sentence
    assert "16:23:11" in sentence and "16:22:17" in sentence
    assert "54s AFTER" in sentence
    assert "only the host can say which" in sentence      # what is genuinely not ours


def test_a_daemon_that_died_inside_a_living_container_is_a_different_cause(pid1):
    """pid 1 OLDER than the run: the container lived and the daemon alone went. Named, because
    it is a genuinely different investigation and must not wear the container's verdict.
    """
    pid1(BOOT + timedelta(seconds=5))
    cause, sentence = orphan_cause.infer(BOOT + timedelta(minutes=30))
    assert cause == "daemon_died"
    assert "NOT recreated" in sentence


def test_an_unanswerable_measurement_says_nothing_at_all(pid1):
    """No last sign of life, or a /proc that will not answer: no inference, so the caller keeps
    the verdict it had. The honest silence is the point — see the module docstring.
    """
    pid1(BOOT)
    assert orphan_cause.infer(None) is None
    pid1(None)
    assert orphan_cause.infer(BOOT) is None
    assert orphan_cause.pid1_started() is None


def test_the_run_record_supplies_its_last_sign_of_life(pid1):
    """`RunInfo.updated` is the last status write — the closest thing to a time of death the box
    keeps — so it is what pid 1's start is held against, per run."""
    pid1(datetime.fromisoformat("2026-10-26T16:23:11+02:00"))
    cause, why = orphan_cause.refine(_run("2026-10-26T16:22:17+02:00"), "unknown", "unrecorded")
    assert cause == "container_recreated" and "54s AFTER" in why
    cause, _ = orphan_cause.refine(_run("2026-10-26T16:30:00+02:00"), "unknown", "unrecorded")
    assert cause == "daemon_died"


def test_a_shutdown_mark_outranks_the_inference(pid1):
    """A mark is a statement of intent by the process that performed the stop. The breadcrumb
    only ever refines `unknown` — the word that read as "nobody can know" and sent three runs
    looking outside the container for something readable from inside it.
    """
    pid1(datetime.fromisoformat("2026-10-26T16:23:11+02:00"))
    run = _run("2026-10-26T16:22:17+02:00")
    assert orphan_cause.refine(run, "daemon_restart", "daemon restart (requested)") \
        == ("daemon_restart", "daemon restart (requested)")
    assert orphan_cause.refine(run, "oom_kill", "the kernel") == ("oom_kill", "the kernel")


@pytest.mark.parametrize("updated", ["", "not a stamp"])
def test_an_unknown_cause_with_nothing_measurable_stays_unknown(pid1, updated):
    """The boot reap's own fallback survives: `unknown` plus its sentence, unchanged. A missing
    or half-written stamp must not fail the boot reap that is trying to close the orphan out."""
    pid1(BOOT)
    assert orphan_cause.refine(_run(updated), "unknown", "cause unrecorded") == (
        "unknown", "cause unrecorded")
