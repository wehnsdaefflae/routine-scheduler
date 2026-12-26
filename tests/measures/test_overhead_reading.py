"""Is a routine dominated by its own process? The median share of its newest measured runs under its
current recipe, judged against the fleet bar: which runs count, when nothing is judged, what a
recipe change resets, and that one shared fold answers every routine without being written to."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from helpers import health_events, write_usage_stream
from rsched.core import memo
from rsched.engine.prompt import finish_digest
from rsched.measures import overhead, overhead_alarm, overhead_reading
from rsched.runs.usage_stream import stream_path
from usage_rows import commit_recipe, share_row, share_stream


def test_the_bar_is_the_calibrated_one():
    """The number separates the routines a person judged healthy from the ones judged dominated by
    their process (docs/run-analytics.md); it moves only with a new calibration."""
    assert overhead_reading.THRESHOLD == 0.27
    assert (overhead_reading.MIN_RUNS, overhead_reading.WINDOW) == (3, 5)


def test_the_reading_is_the_median_of_the_newest_measured_runs(tmp_path):
    """Five newest measured runs of the routine itself: an unmeasured run is left out, never a zero,
    and a child's row is not the routine's."""
    home = tmp_path / "routines"
    rows = [share_row(i + 1, s) for i, s in enumerate([0.9, 0.9, 0.1, 0.4, None, 0.8, 0.3, 0.2])]
    rows.append(share_row(20, 0.99, depth=1))                     # a child's row is not the routine's
    write_usage_stream(home, rows)
    r = overhead_reading.reading(home, "r")
    # the window is the five newest MEASURED runs; the unmeasured one is left out, never a zero
    assert [x["process_share"] for x in r["runs"]] == [0.1, 0.4, 0.8, 0.3, 0.2]
    assert (r["median"], r["over"], r["judged"]) == (0.3, True, True)
    assert overhead_reading.reading(home, "other") is None


def test_too_few_measured_runs_judge_nothing(tmp_path):
    """One long run is no habit."""
    home = tmp_path / "routines"
    share_stream(home, [0.9] * (overhead_reading.MIN_RUNS - 1))
    r = overhead_reading.reading(home, "r")
    assert (r["judged"], r["over"]) == (False, False)


def test_a_routine_under_the_bar_is_not_over(tmp_path):
    """A judged routine whose median stays below the bar."""
    home = tmp_path / "routines"
    share_stream(home, [0.1, 0.2, 0.15])
    assert overhead_reading.reading(home, "r")["over"] is False


def test_a_recipe_change_resets_the_window_and_silences_alarm_and_digest(tmp_path):
    """Runs of the old recipe must not go on telling a repaired routine to revise bookkeeping it no
    longer has: nothing is judged until enough runs exist under the new one."""
    home = tmp_path / "routines"
    d = home / "r"
    d.mkdir(parents=True)
    old = commit_recipe(d, "# old recipe, with a ledger stage\n")
    rows = [share_row(i + 1, 0.6, recipe=old) for i in range(5)]
    write_usage_stream(home, rows)
    assert overhead_reading.reading(home, "r")["over"] is True
    new = commit_recipe(d, "# repaired recipe\n")
    assert overhead_reading.reading(home, "r") is None             # no run of it yet
    assert "PROCESS OVERHEAD" not in finish_digest.digest_section(d)
    assert overhead_alarm.file_if_high(home, "r", "r:x", d) is False
    # a first run under the new recipe UNDER the bar breaks the streak: still unjudged, quiet
    rows.append(share_row(9, 0.1, recipe=new))
    write_usage_stream(home, rows)
    assert overhead_reading.reading(home, "r")["over"] is False
    for n in range(overhead_reading.MIN_RUNS):
        rows.append(share_row(10 + n, 0.6, recipe=new))
        write_usage_stream(home, rows)
        r = overhead_reading.reading(home, "r")
        assert [x["run_id"] for x in r["runs"]] == [x["run_id"] for x in rows[5:]][-5:]
        judged = n + 1 >= overhead_reading.MIN_RUNS - 1     # the 0.1 run counts toward the window
        assert (r["judged"], r["over"]) == (judged, judged and r["median"] >= 0.27)
        assert ("PROCESS OVERHEAD" in finish_digest.digest_section(d)) is r["over"]
    assert overhead_alarm.file_if_high(home, "r", "r:y", d) is True


def test_overhead_that_persists_across_recipe_changes_is_still_over(tmp_path):
    """A routine revised more often than every third run would never be judged: when its newest runs
    of any recipe are all over the bar, one of them under the current recipe, it is over and the
    sentence says why."""
    home = tmp_path / "routines"
    d = home / "r"
    d.mkdir(parents=True)
    rows = []
    for i in range(overhead_reading.MIN_RUNS):
        commit = commit_recipe(d, f"# revision {i}\n")
        rows.append(share_row(i + 1, 0.4, recipe=commit))
    write_usage_stream(home, rows)
    r = overhead_reading.reading(home, "r")
    assert r["over"] and r["persistent"] and r["across_recipes"]
    assert "across recipe changes" in overhead_reading.describe(r)
    assert "across recipe changes" in finish_digest.digest_section(d)
    commit_recipe(d, "# a fresh revision, not yet run\n")
    assert overhead_reading.reading(home, "r") is None, "judged on its predecessor's runs"


def test_a_run_too_short_to_be_evidence_is_set_aside_not_judged(tmp_path):
    """Four landed actions, half of them the run's fixed steps, is no evidence about a recipe."""
    home = tmp_path / "routines"
    write_usage_stream(home, [share_row(i + 1, 0.5, landed=4) for i in range(5)])
    assert overhead_reading.reading(home, "r") is None
    assert overhead_alarm.file_if_high(home, "r", "r:1") is False
    assert health_events(home, event="process_overhead_high") == []
    assert overhead_reading.reading(home, "r") is None


def test_short_runs_leave_the_window_and_the_long_ones_still_judge(tmp_path):
    """A short run is set aside and counted as such; the runs beside it are judged as if it were not
    there."""
    home = tmp_path / "routines"
    rows = [share_row(1, 0.5, landed=4), share_row(2, 0.5, landed=4)]                 # set aside
    rows += [share_row(i + 3, s, landed=20) for i, s in enumerate([0.1, 0.2, 0.15])]
    write_usage_stream(home, rows)
    r = overhead_reading.reading(home, "r")
    assert [x["process_share"] for x in r["runs"]] == [0.1, 0.2, 0.15]
    assert (r["too_short"], r["min_actions"]) == (2, overhead_reading.MIN_ACTIONS)
    assert (r["judged"], r["over"]) == (True, False)


#: A correct run's unavoidable process actions: the outcome script and the finish by rule, and one
#: read of its own plan to orient (`overhead._PROCESS_STATE` makes that read process).
_MANDATORY = [{"say": "x", "kind": "read_file", "path": "state/plan.md"},
              {"say": "x", "kind": "script", "name": "outcome", "args": ["--json"]},
              {"say": "x", "kind": "finish", "status": "ok"}]


#: Bookkeeping a run CHOOSES to do — what the invariant exists to catch.
_DISCRETIONARY = [{"say": "x", "kind": "memory_read", "name": "sources"},
                  {"say": "x", "kind": "memory_write", "name": "sources"},
                  {"say": "x", "kind": "read_rule", "name": "web-research"},
                  {"say": "x", "kind": "edit_file", "path": "state/LEDGER.md"}]

_ROUTINE_DIR = "/home/operator/routines/r"


def _measure(process: list[dict], total: int) -> dict:
    """What the classifier reads off a run of `total` landed actions whose process actions are
    exactly `process` — the rest plain task utils. A real transcript, not a hand-made share."""
    task = {"say": "x", "kind": "util", "name": "web-request", "args": ["get", "https://x/a"]}
    events: list[dict] = [{"type": "header", "run_id": "r:20261129-140000"}]
    for act in [*[task] * (total - len(process)), *process]:
        events.append({"type": "assistant_action", "payload": act})
        if act["kind"] != "finish":                       # the finish leaves no observation
            events.append({"type": "observation", "payload": {"kind": act["kind"], "exit": 0}})
    return overhead.from_events(events, _ROUTINE_DIR)


def test_a_run_that_did_only_what_every_run_must_is_never_over(tmp_path):
    """The outcome script and the finish are taken by rule and one read orients the run: at the
    shortest length that is judged at all, those three leave a correct run far under the bar."""
    least = _measure(_MANDATORY, overhead_reading.MIN_ACTIONS)
    assert (least["process"], least["friction"], least[overhead_reading.BY_RULE]) == (1, 0, 2)
    home = tmp_path / "routines"
    write_usage_stream(home, [share_row(i + 1, least["process_share"],
                                        landed=overhead_reading.MIN_ACTIONS) for i in range(5)])
    r = overhead_reading.reading(home, "r")
    assert (r["too_short"], r["judged"], r["over"]) == (0, True, False)


def test_the_shortest_judged_run_is_twelve_actions(tmp_path):
    """One action fewer and the run is set aside, however high its share."""
    assert overhead_reading.MIN_ACTIONS == 12
    for landed, judged in ((12, True), (11, False)):
        home = tmp_path / str(landed)
        write_usage_stream(home, [share_row(i + 1, 0.5, landed=landed) for i in range(5)])
        assert (overhead_reading.reading(home, "r") is not None) is judged, landed


def test_a_bookkeeping_heavy_run_of_the_same_length_is_still_over(tmp_path):
    """The same twelve actions with bookkeeping the run chose among them read well over the bar:
    excluding the fixed steps must not excuse the real thing."""
    heavy = _measure([*_DISCRETIONARY, *_MANDATORY], overhead_reading.MIN_ACTIONS)
    assert heavy["process"] == 5 and heavy[overhead_reading.BY_RULE] == 2
    assert heavy["process_share"] >= overhead_reading.THRESHOLD
    home = tmp_path / "routines"
    write_usage_stream(home, [share_row(i + 1, heavy["process_share"],
                                   landed=overhead_reading.MIN_ACTIONS) for i in range(5)])
    r = overhead_reading.reading(home, "r")
    assert (r["too_short"], r["judged"], r["over"]) == (0, True, True)
    assert overhead_alarm.file_if_high(home, "r", "r:1") is True


def test_a_fire_the_gate_skipped_is_not_a_run_of_the_window(tmp_path):
    """A skipped fire costs no turn and writes no usage row, so it moves neither the window nor the
    share, and the sentence says MEASURED so nobody counts run directories against it."""
    home = tmp_path / "routines"
    rows = [share_row(i + 1, 0.4) for i in range(overhead_reading.MIN_RUNS)]
    write_usage_stream(home, rows)
    before = overhead_reading.reading(home, "r")
    for n in range(3):                     # what the daemon leaves of a skipped fire
        skip = home / "r" / "runs" / f"2026101{n}-040000"
        skip.mkdir(parents=True)
        (skip / "gate.json").write_text(json.dumps(
            {"version": 1, "decision": "skip", "reason": "Nothing to do"}), encoding="utf-8")
        (skip / "status.json").write_text(json.dumps(
            {"run_id": f"r:2026101{n}-040000", "state": "finished", "turn": 0,
             "outcome": "skipped", "usage": {"in": 0, "out": 0}}), encoding="utf-8")
    memo.reset()                           # recomputed: the skips do not touch the memo's file
    after = overhead_reading.reading(home, "r")
    assert after == before
    assert f"last {overhead_reading.MIN_RUNS} MEASURED runs" in overhead_reading.describe(after)
    assert "MEASURED" in finish_digest.digest_section(home / "r")


def _two_routines(tmp_path: Path) -> Path:
    home = tmp_path / "routines"
    write_usage_stream(home, [share_row(i, s, slug=slug) for i, (s, slug) in enumerate(
        [(0.9, "a"), (0.8, "b"), (0.9, "a"), (0.1, "b"), (0.9, "a"), (0.2, "b")], start=1)])
    memo.reset()
    return home


def _shared(home: Path) -> dict:
    """The cached fold itself, through the same key `reading` uses."""
    path = stream_path(home)
    return memo.memoized_shared(f"overhead-measured:{path}", [path],
                                lambda: overhead_reading._measured(home))


def test_a_reading_from_a_warm_fold_copies_nothing(tmp_path, monkeypatch):
    """The fold spans the fleet and every surface reads it, so a copy per routine would cost the
    square."""
    home = _two_routines(tmp_path)
    assert overhead_reading.reading(home, "a") is not None      # warms the memo

    def no_copy(_value, *_a, **_kw):
        raise AssertionError("a reading copied the fleet-wide fold")

    monkeypatch.setattr(memo, "copy_value", no_copy)
    for slug in ("a", "b", "a", "missing"):
        overhead_reading.reading(home, slug)


def test_no_reading_writes_into_the_shared_fold(tmp_path):
    """A caller may do what it likes with its own reading; the next routine's comes off the same
    fold."""
    home = _two_routines(tmp_path)
    before = copy.deepcopy(_shared(home))
    for slug in ("a", "b", "missing"):
        r = overhead_reading.reading(home, slug)
        if r is not None:                       # a caller may do what it likes with its reading
            r["runs"][0]["process_share"] = -1.0
            r["runs"].clear()
            r["over"] = None
    assert _shared(home) == before


def test_a_mangled_reading_does_not_reach_the_next_caller(tmp_path):
    """The other side of a shared fold: what one caller changed, the next does not see."""
    home = _two_routines(tmp_path)
    first = overhead_reading.reading(home, "a")
    assert first is not None
    expected = copy.deepcopy(first)
    first["runs"][0]["process_share"] = -1.0
    assert overhead_reading.reading(home, "a") == expected
