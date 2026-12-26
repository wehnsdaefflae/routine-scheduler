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
