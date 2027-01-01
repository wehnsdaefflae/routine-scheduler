"""What a fire compares against: the last run that finished ok, passed over by skips, void when a
later run left work behind or the recipe changed since - and not because the config did.
"""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rsched.config import RoutineConfig
from rsched.core.paths import atomic_write_json
from rsched.scheduling.gates import baseline
from rsched.scheduling.gates.baseline import last_ok


def status(run_dir: Path, **fields):
    """A run dir holding this status record."""
    run_dir.mkdir(parents=True)
    atomic_write_json(run_dir / "status.json", fields)


def test_last_ok_passes_over_skips_and_reads_fingerprints(tmp_path):
    runs = tmp_path / "runs"
    status(runs / "20260928-080000", run_id="me:20260928-080000", state="finished",
           outcome="ok")
    atomic_write_json(runs / "20260928-080000" / "gate.json", {"fingerprints": {"a": "f1"}})
    status(runs / "20260929-080000", run_id="me:20260929-080000", state="finished",
           outcome="skipped")
    base, why = last_ok(tmp_path, "me:20260929-090000")
    assert why == "" and base["fingerprints"] == {"a": "f1"}
    assert base["started"].startswith("2026-09-28T08:00:00")


def test_fingerprints_carry_forward_over_a_fire_admitted_before_the_checks(tmp_path):
    """A fire admitted by a BUILT-IN reason asks no check, so it records no fingerprint — and is
    read as the baseline all the same. Without the carry a fingerprint-comparing check answers
    "no fingerprint yet", an unknown the gate counts as work, and where built-in admissions are
    frequent the check admits every fire for ever (R4464: 137 of 280 judged fires).
    """
    runs = tmp_path / "runs"
    status(runs / "20260928-080000", run_id="me:20260928-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260928-080000" / "gate.json",
                      {"decision": "run", "fingerprints": {"issues": "f1"}})
    status(runs / "20260929-080000", run_id="me:20260929-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260929-080000" / "gate.json",
                      {"decision": "run", "reason": "pending inbox", "checks": []})
    base, why = last_ok(tmp_path, "me:20260930-090000")
    assert why == ""
    assert base["fingerprints"] == {"issues": "f1"}
    assert base["fingerprints_from"] == "me:20260928-080000"


def test_only_the_fingerprints_carry_and_never_the_window(tmp_path):
    """`started` / `ended` are what "new since" is measured from: carrying an OLDER run's times
    would re-read work the newer run already did.
    """
    runs = tmp_path / "runs"
    status(runs / "20260928-080000", run_id="me:20260928-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260928-080000" / "gate.json", {"fingerprints": {"a": "f1"}})
    status(runs / "20260929-080000", run_id="me:20260929-080000", state="finished", outcome="ok")
    base, _ = last_ok(tmp_path, "me:20260930-090000")
    assert base["run_id"] == "me:20260929-080000"
    assert base["started"].startswith("2026-09-29T08:00:00")


def test_a_run_that_left_work_behind_stops_the_carry(tmp_path):
    """The walk backwards obeys the same rule as the baseline itself: a run that did not finish
    ok voids what is older than it, its fingerprints included.
    """
    runs = tmp_path / "runs"
    status(runs / "20260927-080000", run_id="me:20260927-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260927-080000" / "gate.json", {"fingerprints": {"a": "old"}})
    status(runs / "20260928-080000", run_id="me:20260928-080000", state="failed",
           outcome="failed")
    status(runs / "20260929-080000", run_id="me:20260929-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260929-080000" / "gate.json", {"checks": []})
    base, _ = last_ok(tmp_path, "me:20260930-090000")
    assert base["fingerprints"] == {} and "fingerprints_from" not in base


def test_a_fire_that_recorded_its_own_fingerprints_carries_nothing(tmp_path):
    """The carry is a fallback, never an override: a baseline with prints of its own is read
    exactly as before, so a check compares against the newest reading there is.
    """
    runs = tmp_path / "runs"
    status(runs / "20260928-080000", run_id="me:20260928-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260928-080000" / "gate.json", {"fingerprints": {"a": "old"}})
    status(runs / "20260929-080000", run_id="me:20260929-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260929-080000" / "gate.json", {"fingerprints": {"a": "new"}})
    base, _ = last_ok(tmp_path, "me:20260930-090000")
    assert base["fingerprints"] == {"a": "new"} and "fingerprints_from" not in base


def test_a_skipped_fire_between_them_does_not_stop_the_carry(tmp_path):
    """A skipped fire processed nothing: its checks READ the state and found no work, so it
    neither voids the baseline nor hides the fingerprints behind it.
    """
    runs = tmp_path / "runs"
    status(runs / "20260927-080000", run_id="me:20260927-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260927-080000" / "gate.json", {"fingerprints": {"a": "f1"}})
    status(runs / "20260928-080000", run_id="me:20260928-080000", state="finished",
           outcome="skipped")
    status(runs / "20260929-080000", run_id="me:20260929-080000", state="finished", outcome="ok")
    atomic_write_json(runs / "20260929-080000" / "gate.json", {"checks": []})
    base, _ = last_ok(tmp_path, "me:20260930-090000")
    assert base["fingerprints"] == {"a": "f1"}


@pytest.mark.parametrize("outcome", ["partial", "failed"])
def test_a_run_that_did_not_finish_ok_means_run_again(tmp_path, outcome):
    status(tmp_path / "runs" / "20260928-080000", run_id="me:20260928-080000",
           state="finished" if outcome == "partial" else "failed", outcome=outcome)
    base, why = last_ok(tmp_path, "me:20260929-090000")
    assert base is None and "left work behind" in why


def test_the_current_run_is_not_its_own_baseline(tmp_path):
    (tmp_path / "runs" / "20260929-090000").mkdir(parents=True)   # no status yet
    base, why = last_ok(tmp_path, "me:20260929-090000")
    assert (base, why) == (None, "")


def test_a_recipe_edit_since_the_last_ok_run_is_work_and_a_config_edit_is_not(tmp_path):
    """An operator's change to the config leaves the gate applying as configured; a revised recipe
    can add work the checks know nothing of."""
    past = time.time() - 3600
    (tmp_path / "main.md").write_text("recipe")
    os.utime(tmp_path / "main.md", (past - 60, past - 60))
    since = datetime.fromtimestamp(past, tz=UTC).isoformat()
    base = {"started": since, "ended": since}
    (tmp_path / "routine.yaml").write_text("run_gate: {enabled: true}\n")
    assert baseline.changed_since(tmp_path, base) == ""
    (tmp_path / "stages").mkdir()
    for name in ("main.md", "tuning.yaml", "stages/scan.md"):
        path = tmp_path / name
        path.write_text("revised")
        assert baseline.changed_since(tmp_path, base) == name
        os.utime(path, (past - 60, past - 60))


def test_the_last_ok_runs_own_finish_line_stamp_is_not_a_change(tmp_path):
    """A finish stamps the finish line, so that write is always newer than the run's start: the
    file counts from the run's END, or no gated routine could ever skip. An edit after that is
    still a change."""
    cfg = RoutineConfig(slug="me", dir=tmp_path)
    started = datetime(2026, 9, 28, 8, 0, tzinfo=UTC).timestamp()
    run_dir = tmp_path / "runs" / "20260928-080000"
    run_dir.mkdir(parents=True)
    (tmp_path / "main.md").write_text("recipe")
    os.utime(tmp_path / "main.md", (started - 60, started - 60))
    stamp = tmp_path / "state" / "finish-line.json"           # the finish stamps the line…
    stamp.parent.mkdir()
    atomic_write_json(stamp, {"outcomes": [], "until": ""})
    os.utime(stamp, (started + 300, started + 300))
    atomic_write_json(run_dir / "status.json",                # …then writes its final status
                      {"run_id": "me:20260928-080000", "state": "finished", "outcome": "ok"})
    os.utime(run_dir / "status.json", (started + 301, started + 301))

    base, why = baseline.baseline_says_run(cfg, "me:20260929-080000")
    assert base is not None and why == ""
    os.utime(stamp, (started + 900, started + 900))           # the operator edits it later
    _, why = baseline.baseline_says_run(cfg, "me:20260929-080000")
    assert why == "state/finish-line.json changed since the last ok run"
