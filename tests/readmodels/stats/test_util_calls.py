"""How often each util ran and how it went: the counts a run recorded, the transcripts of the runs that
recorded none, and the dates of the library's git history. One bad source costs itself."""

import gzip
import json
import logging
import os
import shutil
import subprocess
from pathlib import Path

from helpers import stats_server, write_usage_stream
from rsched.readmodels.stats import util_calls
from rsched.readmodels.stats.util_calls import (
    snapshot_path,
    util_stats,
    write_util_stats_snapshot,
)

UTIL_SRC = '''"""fetch — fetches a page.

usage: gu fetch URL
tags: web
"""
print("ok")
'''


def _add_util(server, name, src=UTIL_SRC):
    d = server.libraries_home / "utils" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.py").write_text(src, encoding="utf-8")


def _run_with_transcript(server, slug, ts, events, *, gz=False):
    d = server.routines_home / slug
    (d / "runs" / ts).mkdir(parents=True, exist_ok=True)
    (d / "routine.yaml").write_text(f"slug: {slug}\n", encoding="utf-8")
    data = "".join(json.dumps(e) + "\n" for e in events)
    path = d / "runs" / ts / "transcript.jsonl"
    if gz:
        with gzip.open(path.with_suffix(path.suffix + ".gz"), "wt", encoding="utf-8") as fh:
            fh.write(data)
    else:
        path.write_text(data, encoding="utf-8")


def _obs(name, *, exit_code=0, missing=False, ts="2026-06-01T08:00:00+00:00"):
    payload = {"kind": "util", "name": name}
    if missing:
        payload["missing"] = True
    else:
        payload["exit"] = exit_code
    return {"ts": ts, "type": "observation", "payload": payload}


def _fetch(server) -> dict:
    """The `fetch` row of a fresh reading."""
    return next(row for row in util_stats(server)["utils"] if row["name"] == "fetch")


def test_the_recorded_counts_add_up_with_the_span_they_cover(tmp_path):
    """A child run counts its own calls. A name the library no longer holds is kept and says so."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    write_usage_stream(server.routines_home, [
        {"run_id": "r:1", "ts": "2026-07-01T07:00:00+00:00",
         "utils": {"fetch": {"ok": 2, "error": 1}}},
        {"run_id": "r:2", "ts": "2026-07-03T07:00:00+00:00",
         "utils": {"fetch": {"ok": 1, "denied": 2, "usage_error": 1},
                   "gone-util": {"ok": 1}}},
        {"run_id": "r:2#sub1", "ts": "2026-07-03T07:05:00+00:00",
         "utils": {"fetch": {"ok": 1}}},
        {"run_id": "r:3", "ts": "2026-07-04T07:00:00+00:00", "utils": {}},
    ])
    out = util_stats(server)
    rows = {r["name"]: r for r in out["utils"]}
    fetch = rows["fetch"]
    assert fetch["executed"] == 6 and fetch["ok"] == 4
    assert fetch["error"] == 1 and fetch["usage_error"] == 1 and fetch["denied"] == 2
    assert fetch["first_executed"].startswith("2026-07-01")
    assert fetch["last_executed"].startswith("2026-07-03")
    assert fetch["in_library"] is True
    assert rows["gone-util"]["in_library"] is False and rows["gone-util"]["ok"] == 1


def test_a_continued_run_is_counted_once_not_once_per_leg(tmp_path):
    """A resumed leg carries the run's counts so far, so its records are one running total and not
    terms of a sum."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    write_usage_stream(server.routines_home, [
        {"run_id": "chat:1", "ts": f"2026-07-01T0{n}:00:00+00:00",
         "utils": {"fetch": {"ok": n}}} for n in (1, 2, 3)])
    out = util_stats(server)
    fetch = {r["name"]: r for r in out["utils"]}["fetch"]
    assert fetch["ok"] == 3 and out["stream_records"] == 1


def test_only_a_run_that_recorded_no_counts_is_read_from_its_transcript(tmp_path):
    """Or it would be counted twice; one that retention compressed is read too. Listing the catalog
    is no execution."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    # covered run: stream has utils for it; its transcript would double count if read
    _run_with_transcript(server, "r", "20260701-070000", [_obs("fetch")])
    # legacy runs: no utils key in any record → backfilled, one of them gzipped
    _run_with_transcript(server, "r", "20260601-070000", [
        _obs("fetch", ts="2026-06-01T07:01:00+00:00"),
        _obs("fetch", exit_code=2, ts="2026-06-01T07:02:00+00:00"),
        _obs("fetch", exit_code=1, ts="2026-06-01T07:03:00+00:00"),
        _obs("ghost", missing=True),
        _obs("list"),   # catalog discovery — never counted
        {"ts": "x", "type": "assistant_action", "payload": {"kind": "util", "name": "fetch"}},
    ])
    _run_with_transcript(server, "r", "20260501-070000",
                         [_obs("fetch", ts="2026-05-01T07:00:00+00:00")], gz=True)
    write_usage_stream(server.routines_home, [
        {"run_id": "r:20260701-070000", "ts": "2026-07-01T07:10:00+00:00",
         "utils": {"fetch": {"ok": 1}}},
        {"run_id": "r:20260601-070000", "ts": "2026-06-01T07:10:00+00:00"},  # pre-stream shape
    ])
    out = util_stats(server)
    rows = {r["name"]: r for r in out["utils"]}
    fetch = rows["fetch"]
    # 1 from the stream + 3 from the plain transcript + 1 from the gz one
    assert fetch["executed"] == 5
    assert fetch["ok"] == 3 and fetch["usage_error"] == 1 and fetch["error"] == 1
    assert fetch["first_executed"].startswith("2026-05-01")   # the gz backfill run
    assert fetch["last_executed"].startswith("2026-07-01")    # the stream record
    assert rows["ghost"]["missing"] == 1 and rows["ghost"]["executed"] == 0
    assert "list" not in rows
    assert out["backfill_runs"] == 2

    # second call: memoized per-file, same answer
    assert util_stats(server) == out


def test_a_transcript_is_read_at_every_level_of_the_run_tree(tmp_path):
    """A child run's own children nest below it."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    _run_with_transcript(server, "r", "20260601-070000", [_obs("fetch")])
    run = server.routines_home / "r" / "runs" / "20260601-070000"
    for level, gz in ((run / "sub" / "1", False), (run / "sub" / "1" / "sub" / "2", False),
                      (run / "sub" / "1" / "sub" / "3", True)):
        level.mkdir(parents=True)
        data = json.dumps(_obs("fetch", exit_code=1)) + "\n"
        if gz:
            with gzip.open(level / "transcript.jsonl.gz", "wt", encoding="utf-8") as fh:
                fh.write(data)
        else:
            (level / "transcript.jsonl").write_text(data, encoding="utf-8")
    fetch = {r["name"]: r for r in util_stats(server)["utils"]}["fetch"]
    assert (fetch["ok"], fetch["error"]) == (1, 3)


def test_only_a_transcript_still_read_is_kept(tmp_path):
    """What the stream has counted since, or retention removed, leaves the table."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    _run_with_transcript(server, "r", "20260601-070000", [_obs("fetch")])
    _run_with_transcript(server, "r", "20260602-070000", [_obs("fetch")])
    def held() -> set[str]:
        return {k for k in util_calls._transcript_memo if k.startswith(str(server.routines_home))}

    util_stats(server)
    assert len(held()) == 2
    write_usage_stream(server.routines_home, [
        {"run_id": "r:20260601-070000", "ts": "2026-06-01T07:10:00+00:00",
         "utils": {"fetch": {"ok": 1}}}])
    shutil.rmtree(server.routines_home / "r" / "runs" / "20260602-070000")
    util_stats(server)
    assert held() == set()


def test_a_util_is_as_old_as_its_first_commit_and_revised_by_its_last(tmp_path):
    """One never committed has no dates, and one never seen running no first run."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    lib = server.libraries_home

    def commit(msg, date):
        subprocess.run(["git", "-C", str(lib), "-c", "user.name=t", "-c", "user.email=t@t",
                        "add", "-A"], capture_output=True, check=True)
        subprocess.run(["git", "-C", str(lib), "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-qm", msg], capture_output=True, check=True,
                       env={**os.environ, "GIT_COMMITTER_DATE": date,
                            "GIT_AUTHOR_DATE": date})

    subprocess.run(["git", "-C", str(lib), "init", "-q"], capture_output=True, check=True)
    commit("create fetch", "2026-05-01T10:00:00+00:00")
    (lib / "utils" / "fetch" / "main.py").write_text(UTIL_SRC + "# v2\n", encoding="utf-8")
    commit("revise fetch", "2026-06-15T10:00:00+00:00")
    _add_util(server, "fresh")   # in the library but never committed: no dates

    out = util_stats(server)
    rows = {r["name"]: r for r in out["utils"]}
    assert rows["fetch"]["created"].startswith("2026-05-01")
    assert rows["fetch"]["revised"].startswith("2026-06-15")
    assert rows["fresh"]["created"] is None and rows["fresh"]["revised"] is None
    assert rows["fresh"]["executed"] == 0 and rows["fresh"]["first_executed"] is None


def test_an_instance_with_neither_utils_nor_runs_has_no_rows(tmp_path):
    """The empty reading."""
    out = util_stats(stats_server(tmp_path))
    assert out["utils"] == [] and out["backfill_runs"] == 0


def test_a_line_that_is_not_an_event_skips_the_line_not_the_transcript(tmp_path):
    """Any JSON value may stand on a line."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    _run_with_transcript(server, "r", "20260601-070000", [_obs("fetch"), [1, 2], _obs("fetch")])
    assert {r["name"]: r for r in util_stats(server)["utils"]}["fetch"]["ok"] == 2


def test_a_transcript_that_cannot_be_read_costs_itself(tmp_path, monkeypatch):
    """The run is visited, and the runs after it and every other source still count."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    _run_with_transcript(server, "r", "20260601-070000",
                         [_obs("fetch", ts="2026-06-01T07:01:00+00:00")])
    write_usage_stream(server.routines_home, [
        {"run_id": "r:stream", "ts": "2026-07-01T07:00:00+00:00",
         "utils": {"fetch": {"ok": 1}}},
    ])

    _run_with_transcript(server, "r", "20260602-070000", [_obs("fetch")])
    real = util_calls._scan_transcript

    def boom(path):
        if path.parent.name == "20260601-070000":
            raise ValueError("corrupt transcript")
        return real(path)

    monkeypatch.setattr(util_calls, "_scan_transcript", boom)
    out = util_calls.util_stats(server)     # must not raise
    rows = {r["name"]: r for r in out["utils"]}
    assert rows["fetch"]["ok"] == 2
    assert out["backfill_runs"] == 2


def test_a_home_that_cannot_be_listed_costs_itself(tmp_path, monkeypatch):
    """What the other home holds is kept."""
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    _run_with_transcript(server, "r", "20260601-070000",
                         [_obs("fetch", ts="2026-06-01T07:01:00+00:00")])
    server.conversations_home.mkdir(parents=True, exist_ok=True)

    real_iterdir = Path.iterdir

    def maybe_boom(self):
        if self == server.conversations_home:
            raise PermissionError("cannot enumerate conversations_home")
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", maybe_boom)
    out = util_calls.util_stats(server)          # must not raise
    rows = {r["name"]: r for r in out["utils"]}
    assert rows["fetch"]["ok"] == 1      # routines_home backfill still counted


def test_the_snapshot_is_the_reading_where_a_jailed_util_can_open_it(tmp_path, monkeypatch):
    """Stamped, and under the state home rather than `.control/`."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    server = stats_server(tmp_path)
    _add_util(server, "fetch")
    write_usage_stream(server.routines_home, [
        {"run_id": "r:1", "ts": "2026-07-01T07:00:00+00:00",
         "utils": {"fetch": {"ok": 2, "error": 1}}},
    ])

    returned = write_util_stats_snapshot(server)
    path = snapshot_path()
    assert path == tmp_path / "state" / "routine-scheduler" / "util-stats.json"
    assert path.is_file()

    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk == returned
    assert on_disk["generated"]                       # ISO stamp present
    rows = {r["name"]: r for r in on_disk["utils"]}
    assert rows["fetch"]["executed"] == 3 and rows["fetch"]["ok"] == 2


def test_a_reading_that_raised_still_leaves_a_snapshot_saying_so(tmp_path, monkeypatch):
    """An absent file says less."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    server = stats_server(tmp_path)

    def boom(_server):
        raise RuntimeError("compute failed")

    monkeypatch.setattr(util_calls, "util_stats", boom)
    returned = write_util_stats_snapshot(server)     # must not raise
    path = snapshot_path()
    assert path.is_file()                            # dir + file created despite the failure
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk == returned
    assert on_disk["error"] == "util_stats computation failed"
    assert on_disk["utils"] == [] and on_disk["generated"]


def test_a_snapshot_that_cannot_be_written_is_returned_and_logged(tmp_path, monkeypatch, caplog):
    """Statistics never break a run, and the log names what failed."""
    blocker = tmp_path / "blocker"
    blocker.write_text("i am a file, not a dir", encoding="utf-8")
    monkeypatch.setenv("XDG_STATE_HOME", str(blocker / "state"))
    server = stats_server(tmp_path)

    with caplog.at_level(logging.WARNING):
        returned = write_util_stats_snapshot(server)     # must NOT raise
    assert not snapshot_path().exists()                  # the write genuinely failed
    assert "generated" in returned                       # computed data still returned
    assert any("snapshot write" in r.getMessage() and "failed" in r.getMessage()
               for r in caplog.records)
