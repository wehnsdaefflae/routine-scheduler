"""The checks that read this machine: folders, state files, repositories, the fleet's run record
and the calendar. Each answers "no work" only when it knows there is none.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import UTC, datetime, timedelta

import pytest

from kit_context import NOW, kit_context, ok_since, one
from rsched.core.paths import atomic_write_json
from rsched.scheduling.gates import checks as gate_checks
from rsched.scheduling.gates.kit import run as kit


@pytest.fixture
def routine(tmp_path):
    d = tmp_path / "routine"
    (d / "state").mkdir(parents=True)
    return d


def test_every_check_needs_a_baseline_or_reports_work(tmp_path, routine):
    """No earlier ok run is nothing to compare against."""
    out = kit.evaluate(kit_context(tmp_path, [{"kind": "max_quiet", "days": 3}]))
    assert out["decision"] == "run"
    assert "nothing to compare against" in one(out)["reason"]


def test_every_row_says_what_that_check_cost_of_the_deadline(tmp_path, routine, monkeypatch):
    """Nothing else times a gate: a check at 44s of a 45s deadline and one at 0.3s are identical
    in every other field the row carries, right up to the fire that is lost. A check that RAISED
    is timed too — one that spends the deadline failing is exactly the one worth seeing."""
    def slow(_check, _ctx):
        raise RuntimeError("the mailbox refused the login")

    monkeypatch.setitem(kit.CHECKS, "max_quiet", slow)
    ticks = iter([100.0, 100.25])
    monkeypatch.setattr(kit.time, "perf_counter", lambda: next(ticks))
    row = one(kit.evaluate(kit_context(tmp_path, [{"kind": "max_quiet", "days": 3}])))
    assert row["work"] is True and row["unknown"] is True
    assert row["elapsed_s"] == 0.25


def test_max_quiet_is_a_backstop(tmp_path, routine):
    fresh = kit.evaluate(kit_context(tmp_path, [{"kind": "max_quiet", "days": 3}],
                                 last_ok=ok_since(24)))
    assert fresh["decision"] == "skip" and fresh["reason"].startswith("Nothing to do")
    stale = kit.evaluate(kit_context(tmp_path, [{"kind": "max_quiet", "days": 3}],
                                 last_ok=ok_since(24 * 4)))
    assert stale["decision"] == "run"


# ---- folders ----------------------------------------------------------------------------------


def ok_started_now() -> dict:
    """A last ok run that started on the REAL clock, between files made before and after it: the
    filesystem stamps an inode with that clock, coarsely, and `files_changed` reads the stamp.
    The two pauses are longer than its grain."""
    time.sleep(0.02)
    started = datetime.now(UTC)
    time.sleep(0.02)
    return {"run_id": "me:x", "started": started.isoformat(), "fingerprints": {}}


def test_files_changed_compares_against_the_last_ok_run(tmp_path, routine):
    watched = tmp_path / "watched"
    watched.mkdir()
    (watched / "old.txt").write_text("x")
    last_ok = ok_started_now()
    check = [{"kind": "files_changed", "paths": [str(watched)]}]
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=last_ok))["decision"] == "skip"
    (watched / "new.txt").write_text("y")          # written after the last ok run started
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=last_ok))["decision"] == "run"


def test_a_file_that_arrives_with_an_old_mtime_is_new(tmp_path, routine):
    """A move, `rsync -a`, an unpacked archive and every sync client keep a file's own mtime; what
    says it is new to the folder is its inode's change."""
    watched = tmp_path / "watched"
    watched.mkdir()
    last_ok = ok_started_now()
    arrived = watched / "photo.jpg"
    arrived.write_text("x")
    week_ago = (datetime.now(UTC) - timedelta(days=7)).timestamp()
    os.utime(arrived, (week_ago, week_ago))
    check = [{"kind": "files_changed", "paths": [str(watched)]}]
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=last_ok))["decision"] == "run"


def test_files_changed_nonempty_mode_ignores_time(tmp_path, routine):
    intake = tmp_path / "intake"
    intake.mkdir()
    check = [{"kind": "files_changed", "paths": [str(intake)], "nonempty": True}]
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1)))["decision"] == "skip"
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "skip"     # nor a last run
    (intake / "doc.pdf").write_text("z")
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1)))["decision"] == "run"


def test_nonempty_does_not_see_a_file_the_routine_filed_away(tmp_path, routine):
    """An intake folder is emptied by moving its files into an archive BESIDE them. R4361: the
    walk was recursive, so `events/done/x.json` still answered "x.json is waiting in events"
    and the fire was admitted for work that had been finished days before — on an empty queue.
    """
    intake = tmp_path / "events"
    (intake / "done").mkdir(parents=True)
    check = [{"kind": "files_changed", "paths": [str(intake)], "glob": "*.json",
              "nonempty": True}]
    (intake / "ev.json").write_text("{}")
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1)))["decision"] == "run"
    (intake / "ev.json").rename(intake / "done" / "ev.json")        # the routine filed it away
    out = kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1)))
    assert out["decision"] == "skip", one(out)["reason"]


def test_nonempty_still_reaches_subfolders_when_the_glob_asks(tmp_path, routine):
    """A folder whose work really does arrive in subfolders says so with `**`."""
    intake = tmp_path / "events"
    (intake / "sub").mkdir(parents=True)
    (intake / "sub" / "ev.json").write_text("{}")
    shallow = [{"kind": "files_changed", "paths": [str(intake)], "glob": "*.json",
                "nonempty": True}]
    deep = [{"kind": "files_changed", "paths": [str(intake)], "glob": "**/*.json",
             "nonempty": True}]
    assert kit.evaluate(kit_context(tmp_path, shallow, last_ok=ok_since(1)))["decision"] == "skip"
    assert kit.evaluate(kit_context(tmp_path, deep, last_ok=ok_since(1)))["decision"] == "run"


def test_the_since_mode_still_watches_the_whole_tree(tmp_path, routine):
    """Only `nonempty` asks "is work waiting HERE". "Changed since the last run" keeps its
    whole-tree walk: a file that changed anywhere underneath really did change.
    """
    watched = tmp_path / "watched"
    (watched / "deep").mkdir(parents=True)
    last_ok = ok_started_now()
    check = [{"kind": "files_changed", "paths": [str(watched)]}]
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=last_ok))["decision"] == "skip"
    (watched / "deep" / "new.txt").write_text("y")
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=last_ok))["decision"] == "run"


def test_a_missing_folder_is_work_not_silence(tmp_path, routine):
    check = [{"kind": "files_changed", "paths": [str(tmp_path / "gone")]}]
    out = kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1)))
    assert out["decision"] == "run" and "could not check" in one(out)["reason"]


def test_sources_without_outputs_are_a_queue(tmp_path, routine):
    folder = tmp_path / "videos"
    folder.mkdir()
    (folder / "a.mp4").write_text("x")
    (folder / "a [done].mp4").write_text("x")
    check = [{"kind": "unpaired_files", "path": str(folder), "match": "*.mp4",
              "output": "{stem} [done]{suffix}", "exclude": ["tmp*"]}]
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "skip"
    (folder / "b.mp4").write_text("x")
    out = kit.evaluate(kit_context(tmp_path, check))
    assert out["decision"] == "run" and "b.mp4" in out["reason"]


# ---- the routine's state ----------------------------------------------------------------------


def test_state_pending(tmp_path, routine):
    check = [{"kind": "state", "file": "state/queue.json", "key": "pending"}]
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "skip"   # no file, no work
    atomic_write_json(routine / "state/queue.json", {"pending": []})
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "skip"
    atomic_write_json(routine / "state/queue.json", {"pending": [{"id": 1}]})
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "run"
    (routine / "state/queue.json").write_text("{not json")
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "run"   # unreadable = work


def test_a_phase_is_work_unless_it_is_a_waiting_value(tmp_path, routine):
    atomic_write_json(routine / "state/phase.json", {"phase": "wind-down"})
    check = [{"kind": "state", "file": "state/phase.json", "key": "phase",
              "idle_values": ["wind-down", "frozen"]}]
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "skip"
    atomic_write_json(routine / "state/phase.json", {"phase": "steady"})
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "run"
    (routine / "state/phase.json").unlink()
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "run"      # unknown phase = work


def test_an_item_lacking_its_verdict_is_work(tmp_path, routine):
    atomic_write_json(routine / "state/models.json", [{"id": "a", "verdict": "usable"}])
    out = kit.evaluate(kit_context(tmp_path, [{"kind": "state", "file": "state/models.json",
                                         "key": "items", "missing_field": "verdict"}]))
    assert out["decision"] == "run"                                  # no `items` key: unknown
    atomic_write_json(routine / "state/models.json", {"items": [{"id": "a", "verdict": "ok"}]})
    same = [{"kind": "state", "file": "state/models.json", "key": "items",
             "missing_field": "verdict"}]
    assert kit.evaluate(kit_context(tmp_path, same))["decision"] == "skip"
    atomic_write_json(routine / "state/models.json", {"items": [{"id": "a"}]})
    assert kit.evaluate(kit_context(tmp_path, same))["decision"] == "run"


def test_a_whole_file_list_lacking_a_field_is_work(tmp_path, routine):
    atomic_write_json(routine / "state/models.json", [{"id": "a", "verdict": "usable"}])
    check = [{"kind": "state", "file": "state/models.json", "missing_field": "verdict"}]
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "skip"
    atomic_write_json(routine / "state/models.json", [{"id": "a", "verdict": "ok"}, {"id": "b"}])
    out = kit.evaluate(kit_context(tmp_path, check))
    assert out["decision"] == "run" and "1 item(s)" in out["reason"]


# ---- a repository, and the fleet's run record --------------------------------------------------


def test_repo_changed(tmp_path, routine):
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "one"], check=True)
    check = [{"kind": "repo_changed", "path": str(repo), "id": "r"}]
    fp = one(kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1))))["fingerprint"]
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1, {"r": fp})))[
        "decision"] == "skip"
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "two"], check=True)
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(1, {"r": fp})))[
        "decision"] == "run"


def test_runs_since_counts_other_routines_only(tmp_path, routine):
    usage = tmp_path / ".control" / "workflow-usage.jsonl"
    usage.parent.mkdir()
    rows = [{"routine": "me", "ts": NOW.isoformat()},
            {"routine": "other", "ts": (NOW - timedelta(hours=5)).isoformat()},
            {"routine": "child", "ts": NOW.isoformat(), "depth": 1}]
    usage.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    check = [{"kind": "runs_since", "min_runs": 1}]
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(2)))["decision"] == "skip"
    with usage.open("a") as fh:
        fh.write(json.dumps({"routine": "other", "ts": NOW.isoformat()}) + "\n")
    assert kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(2)))["decision"] == "run"


def test_runs_since_skips_a_row_that_is_not_an_object(tmp_path, routine):
    """One bad row in a hand-trimmed or torn stream; the runs around it still count. The reason is
    read too, because a crash on the bad row also reads as work."""
    usage = tmp_path / ".control" / "workflow-usage.jsonl"
    usage.parent.mkdir()
    usage.write_text('[1, 2]\n"text"\n'
                     + json.dumps({"routine": "other", "ts": NOW.isoformat()}) + "\n")
    check = [{"kind": "runs_since", "min_runs": 1}]
    out = kit.evaluate(kit_context(tmp_path, check, last_ok=ok_since(2)))
    assert out["decision"] == "run" and "1 run(s) of other routines" in one(out)["reason"]


# ---- the calendar -----------------------------------------------------------------------------


def test_weekdays(tmp_path, routine):
    today = NOW.weekday()
    due = [{"kind": "weekdays", "days": [today]}]
    assert kit.evaluate(kit_context(tmp_path, due, last_ok=ok_since(30)))["decision"] == "run"
    assert kit.evaluate(kit_context(tmp_path, due, last_ok=ok_since(1)))["decision"] == "skip"
    other = [{"kind": "weekdays", "days": [(today + 1) % 7]}]
    assert kit.evaluate(kit_context(tmp_path, other, last_ok=ok_since(30)))["decision"] == "skip"


def test_date_windows_and_run_kept_dates(tmp_path, routine):
    window = [{"kind": "dates", "from": "2026-09-20", "until": "2026-09-30"}]
    assert kit.evaluate(kit_context(tmp_path, window))["decision"] == "run"
    later = [{"kind": "dates", "from": "2026-10-17", "until": "2026-10-31"}]
    assert kit.evaluate(kit_context(tmp_path, later))["decision"] == "skip"
    atomic_write_json(routine / "state/due.json", {"due": ["2026-10-02", "2026-12-01"]})
    kept = [{"kind": "dates", "file": "state/due.json", "key": "due", "within_days": 3}]
    assert kit.evaluate(kit_context(tmp_path, kept))["decision"] == "run"      # 2 Oct is 3 days out
    kept[0]["within_days"] = 1
    assert kit.evaluate(kit_context(tmp_path, kept))["decision"] == "skip"


def test_a_finished_items_date_is_never_due(tmp_path, routine):
    atomic_write_json(routine / "state/obligations.json", {"obligations": [
        {"id": "a", "due_date": "2026-08-01", "status": "sent"},
        {"id": "b", "due_date": "2026-10-20", "status": "open"},
        {"id": "c", "due_date": None, "status": "needs-user-input"}]})
    check = [{"kind": "dates", "file": "state/obligations.json", "key": "obligations.*.due_date",
              "done_key": "status", "done_values": ["sent", "done"], "within_days": 4}]
    assert gate_checks.validate(check) == []
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "skip"   # a is done, b is far
    check[0]["done_values"] = ["done"]
    assert kit.evaluate(kit_context(tmp_path, check))["decision"] == "run"    # a is overdue again
    bad = [{"kind": "dates", "file": "state/x.json", "key": "due", "done_key": "status"}]
    assert gate_checks.validate(bad)


def test_a_negative_lead_time_is_refused():
    """`within_days` counts a date EARLY; a negative one would count it late, and a duty due today
    would read as not due."""
    bad = [{"kind": "dates", "file": "state/d.json", "key": "due", "within_days": -2}]
    assert any("within_days" in p for p in gate_checks.validate(bad))
    assert gate_checks.validate([{**bad[0], "within_days": 0}]) == []


def test_done_items_that_are_not_records_are_work(tmp_path, routine):
    """With `done_key` each item is a record holding its date and its status; bare dates there
    cannot be read as configured."""
    atomic_write_json(routine / "state/d.json", {"items": ["2026-09-01"]})
    check = [{"kind": "dates", "file": "state/d.json", "key": "items.*.due",
              "done_key": "status"}]
    out = kit.evaluate(kit_context(tmp_path, check))
    assert out["decision"] == "run" and "could not check" in one(out)["reason"]
