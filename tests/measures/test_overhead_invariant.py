"""The process-overhead INVARIANT: each run's measured split (measures/overhead.py) read back as a
routine's median over its last runs (measures/overhead_reading.py), and the four places that
reading reaches — the health event (measures/overhead_alarm.py), the setup surface's row, `rsched
validate` through that row, and the boot digest's FINISH block — plus the one-shot backfill."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from helpers import health_events, measured_run, write_usage_stream
from rsched.cli import validate
from rsched.core import memo
from rsched.engine.prompt import finish_digest
from rsched.measures import overhead, overhead_alarm, overhead_reading
from rsched.setup.routine import overhead_nodes


def _row(i: int, share: float | None, *, slug: str = "r", depth: int = 0,
         recipe: str | None = None, landed: int = 20) -> dict:
    """A measured row whose counts sum to `landed` — a real run's scale, not two actions. The
    reading reads the RECORDED `process_share` and never recomputes it, so `share` is verbatim;
    the counts carry the total `overhead_reading.MIN_ACTIONS` is read against. `landed` under the floor
    makes a run too short to be evidence."""
    rec = measured_run(i, slug=slug)
    rec["depth"], rec["recipe_commit"] = depth, recipe     # a dir with no git: recipe None
    if share is not None:
        process = round(share * landed)
        rec["quality"]["overhead"] = {"task": landed - process, "process": process,
                                      "friction": 0, "process_share": share}
    return rec


def _stream(home, shares, **kw) -> None:
    write_usage_stream(home, [_row(i + 1, s, **kw) for i, s in enumerate(shares)])


def test_the_reading_is_the_median_of_the_newest_measured_depth0_runs(tmp_path):
    home = tmp_path / "routines"
    rows = [_row(i + 1, s) for i, s in enumerate([0.9, 0.9, 0.1, 0.4, None, 0.5, 0.3, 0.2])]
    rows.append(_row(20, 0.99, depth=1))                     # a child's row is not the routine's
    write_usage_stream(home, rows)
    r = overhead_reading.reading(home, "r")
    # the window is the five newest MEASURED runs; the unmeasured one is left out, never a zero
    assert [x["process_share"] for x in r["runs"]] == [0.1, 0.4, 0.5, 0.3, 0.2]
    assert (r["median"], r["over"], r["judged"]) == (0.3, True, True)
    assert overhead_reading.reading(home, "other") is None


def test_too_few_measured_runs_judge_nothing(tmp_path):
    home = tmp_path / "routines"
    _stream(home, [0.9] * (overhead_reading.MIN_RUNS - 1))
    r = overhead_reading.reading(home, "r")
    assert (r["judged"], r["over"]) == (False, False)


def test_a_routine_under_the_bar_is_not_over(tmp_path):
    home = tmp_path / "routines"
    _stream(home, [0.1, 0.2, 0.15])
    assert overhead_reading.reading(home, "r")["over"] is False


def test_the_alarm_files_once_a_day_and_a_restart_does_not_refile(tmp_path):
    home = tmp_path / "routines"
    _stream(home, [0.5, 0.6, 0.4])
    assert overhead_alarm.file_if_high(home, "r", "r:1") is True
    memo.reset()                       # a new process: nothing remembered but the stream itself
    assert overhead_alarm.file_if_high(home, "r", "r:2") is False
    [ev] = health_events(home, event="process_overhead_high")
    assert (ev["routine"], ev["median"], ev["threshold"]) == ("r", 0.5, overhead_reading.THRESHOLD)
    assert ev["runs"] == ["r:20261001-050000", "r:20261002-050000", "r:20261003-050000"]
    later = datetime.now(UTC) + timedelta(hours=overhead_alarm.LATCH_HOURS + 1)
    assert overhead_alarm.filed_recently(home, "r", now=later) is False


def test_the_alarm_is_silent_under_the_bar(tmp_path):
    home = tmp_path / "routines"
    _stream(home, [0.1, 0.1, 0.1])
    assert overhead_alarm.file_if_high(home, "r", "r:1") is False
    assert health_events(home, event="process_overhead_high") == []


def _cfg(tmp_path, *, enabled: bool = True):
    return SimpleNamespace(slug="r", dir=tmp_path / "routines" / "r", enabled=enabled)


def test_the_surface_row_names_the_figure_and_the_recipe_remedy(tmp_path):
    home = tmp_path / "routines"
    _stream(home, [0.5, 0.6, 0.4])
    server = SimpleNamespace(routines_home=home)
    [node] = overhead_nodes(server, _cfg(tmp_path))
    assert (node["id"], node["severity"], node["source"]) == (
        "recipe:overhead", "note", {"recipe": "overhead"})
    assert node["fix"] == {"kind": "revise_recipe", "share": "50%"}
    assert "50%" in node["why"] and "27%" in node["why"]
    assert overhead_nodes(server, _cfg(tmp_path, enabled=False)) == []


def test_validate_prints_a_note_and_stays_green(cli_server, make_routine, capsys):
    from helpers import declare_outcome

    d = make_routine(slug="testr")
    declare_outcome(d)
    _stream(cli_server.routines_home, [0.5, 0.6, 0.4], slug="testr",
            recipe=overhead_reading.current_recipe(d))
    assert validate.cmd_validate(SimpleNamespace(routine="testr")) == 0
    out = capsys.readouterr().out
    assert "NOTE  recipe:overhead: its runs are dominated by its own process" in out
    assert "fix: revise its recipe so its runs stop spending 50%" in out


def test_the_finish_block_says_it_beside_the_recipe_ask(tmp_path):
    home = tmp_path / "routines"
    d = home / "r"
    d.mkdir(parents=True)
    _stream(home, [0.5, 0.6, 0.4])
    block = finish_digest.digest_section(d)
    assert block.index("RECIPE REVISIONS:") < block.index("PROCESS OVERHEAD: for this routine,")
    assert "spent 50% of their actions" in block
    assert "PROCESS OVERHEAD" not in finish_digest.digest_section(d, recipe_ask=False)
    _stream(home, [0.1, 0.1, 0.1, 0.1])          # a different size: the memo sees the change
    assert "PROCESS OVERHEAD" not in finish_digest.digest_section(d)


def _commit_recipe(d, text: str) -> str:
    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              cwd=d, check=True, capture_output=True, text=True).stdout.strip()
    if not (d / ".git").is_dir():
        git("init", "-q")
    (d / "main.md").write_text(text, encoding="utf-8")
    git("add", "main.md")
    git("commit", "-qm", "recipe")
    return git("log", "-1", "--format=%H")


def test_a_recipe_change_resets_the_window_and_silences_alarm_and_digest(tmp_path):
    """The 2026-11-06 sweep cut every recipe's bookkeeping in one go: the runs of the OLD
    recipe must not go on telling the repaired routine to revise bookkeeping it no longer has —
    nothing is judged until MIN_RUNS runs exist under the new recipe."""
    home = tmp_path / "routines"
    d = home / "r"
    d.mkdir(parents=True)
    old = _commit_recipe(d, "# old recipe, with a ledger stage\n")
    rows = [_row(i + 1, 0.6, recipe=old) for i in range(5)]
    write_usage_stream(home, rows)
    assert overhead_reading.reading(home, "r")["over"] is True
    new = _commit_recipe(d, "# repaired recipe\n")
    assert overhead_reading.reading(home, "r") is None             # no run of it yet
    assert "PROCESS OVERHEAD" not in finish_digest.digest_section(d)
    assert overhead_alarm.file_if_high(home, "r", "r:x", d) is False
    # a first run under the new recipe UNDER the bar breaks the streak: still unjudged, quiet
    rows.append(_row(9, 0.1, recipe=new))
    write_usage_stream(home, rows)
    assert overhead_reading.reading(home, "r")["over"] is False
    for n in range(overhead_reading.MIN_RUNS):
        rows.append(_row(10 + n, 0.6, recipe=new))
        write_usage_stream(home, rows)
        r = overhead_reading.reading(home, "r")
        assert [x["run_id"] for x in r["runs"]] == [x["run_id"] for x in rows[5:]][-5:]
        judged = n + 1 >= overhead_reading.MIN_RUNS - 1     # the 0.1 run counts toward the window
        assert (r["judged"], r["over"]) == (judged, judged and r["median"] >= 0.27)
        assert ("PROCESS OVERHEAD" in finish_digest.digest_section(d)) is r["over"]
    assert overhead_alarm.file_if_high(home, "r", "r:y", d) is True


def test_overhead_that_persists_across_recipe_changes_is_still_over(tmp_path):
    """2026-11-19: freelance-hunter's recipe changed nine times in eight days, so its window
    never reached MIN_RUNS and runs reading 0.36-0.42 were never judged. When the newest
    MIN_RUNS runs of ANY recipe are all over the bar — one of them under the current recipe,
    so the recipe has shown it is still over — the routine is over, and says why."""
    home = tmp_path / "routines"
    d = home / "r"
    d.mkdir(parents=True)
    rows = []
    for i in range(overhead_reading.MIN_RUNS):
        commit = _commit_recipe(d, f"# revision {i}\n")
        rows.append(_row(i + 1, 0.4, recipe=commit))
    write_usage_stream(home, rows)
    r = overhead_reading.reading(home, "r")
    assert r["over"] and r["persistent"] and r["across_recipes"]
    assert "across recipe changes" in overhead_reading.describe(r)
    assert "across recipe changes" in finish_digest.digest_section(d)
    _commit_recipe(d, "# a fresh revision, not yet run\n")
    assert overhead_reading.reading(home, "r") is None, "judged on its predecessor's runs"


def test_a_run_too_short_to_be_evidence_is_set_aside_not_judged(tmp_path):
    """`library-sync`'s measured shape (R3390 via R3404): FOUR landed actions — two task utils,
    the outcome script and the finish — reading 0.5 for doing everything right. Two actions of a
    correct run are process by rule, so its bar is unreachable; such a run is not evidence."""
    home = tmp_path / "routines"
    write_usage_stream(home, [_row(i + 1, 0.5, landed=4) for i in range(5)])
    assert overhead_reading.reading(home, "r") is None
    assert overhead_alarm.file_if_high(home, "r", "r:1") is False
    assert health_events(home, event="process_overhead_high") == []
    server = SimpleNamespace(routines_home=home)
    assert overhead_nodes(server, _cfg(tmp_path)) == []


def test_short_runs_leave_the_window_and_the_long_ones_still_judge(tmp_path):
    home = tmp_path / "routines"
    rows = [_row(1, 0.5, landed=4), _row(2, 0.5, landed=4)]                 # set aside
    rows += [_row(i + 3, s, landed=20) for i, s in enumerate([0.1, 0.2, 0.15])]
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
_ROUTINE_DIR = "/home/mark/routines/r"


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


def test_a_run_whose_only_process_is_unavoidable_is_never_over(tmp_path):
    """The defect the floor exists to stop: a short mechanical run does nothing wrong and the
    measure calls it bookkeeping-dominated. Since D331 the floor is far below the bar — two of
    the mandatory three (the outcome script and the finish) are `by_rule`, counted and not
    charged, so only the orienting plan read is left in the numerator."""
    at_floor = _measure(_MANDATORY, overhead_reading.MIN_ACTIONS)
    assert (at_floor["process"], at_floor["friction"], at_floor[overhead_reading.BY_RULE]) == (1, 0, 2)
    assert at_floor["process_share"] == round(1 / overhead_reading.MIN_ACTIONS, 3) < overhead_reading.THRESHOLD
    home = tmp_path / "judged"
    write_usage_stream(home, [_row(i + 1, at_floor["process_share"],
                                   landed=overhead_reading.MIN_ACTIONS) for i in range(5)])
    r = overhead_reading.reading(home, "r")
    assert (r["too_short"], r["judged"], r["over"]) == (0, True, False)

    # One action shorter is still under the bar NOW — the old 3/11 = 0.273 that the floor was
    # derived to exclude is 1/11 = 0.091 since D331. MIN_ACTIONS is kept all the same (see its
    # own prose): it is conservative rather than derived, and nothing authorized judging shorter
    # runs. So this run is set aside as no evidence, which is what the rest of this asserts.
    shorter = _measure(_MANDATORY, overhead_reading.MIN_ACTIONS - 1)
    assert shorter["process_share"] < overhead_reading.THRESHOLD
    home = tmp_path / "set-aside"
    write_usage_stream(home, [_row(i + 1, shorter["process_share"],
                                   landed=overhead_reading.MIN_ACTIONS - 1) for i in range(5)])
    assert overhead_reading.reading(home, "r") is None
    assert overhead_alarm.file_if_high(home, "r", "r:1") is False
    assert health_events(home, event="process_overhead_high") == []


def test_a_bookkeeping_heavy_run_of_the_same_length_is_still_over(tmp_path):
    """The floor must not buy its quiet by excusing the real thing: the same MIN_ACTIONS actions
    with discretionary bookkeeping among them read well over the bar and are flagged."""
    # 4 discretionary + the plan read = 5 charged of 12, and the outcome script and finish are
    # by_rule beside them: the exclusion must not buy its quiet by excusing the real thing.
    heavy = _measure([*_DISCRETIONARY, *_MANDATORY], overhead_reading.MIN_ACTIONS)
    assert heavy["process"] == 5 and heavy[overhead_reading.BY_RULE] == 2
    assert heavy["process_share"] >= overhead_reading.THRESHOLD
    home = tmp_path / "routines"
    write_usage_stream(home, [_row(i + 1, heavy["process_share"],
                                   landed=overhead_reading.MIN_ACTIONS) for i in range(5)])
    r = overhead_reading.reading(home, "r")
    assert (r["too_short"], r["judged"], r["over"]) == (0, True, True)
    assert overhead_alarm.file_if_high(home, "r", "r:1") is True


def test_the_floor_is_derived_from_the_bar_and_the_unavoidable_process_actions():
    """Not a chosen number: the outcome script, the finish and one read of the run's own plan or
    phase are process in every routine, so the floor under any correct run's share is 3/total.
    MIN_ACTIONS is the smallest total at which that floor alone cannot clear the bar — one lower
    would flag a run that did everything right, one higher would stop judging real runs."""
    unavoidable = 3
    assert unavoidable / overhead_reading.MIN_ACTIONS < overhead_reading.THRESHOLD
    assert unavoidable / (overhead_reading.MIN_ACTIONS - 1) >= overhead_reading.THRESHOLD


def test_a_gate_skipped_fire_is_not_a_run_in_the_window(tmp_path):
    """A fire a routine's gate REFUSES costs no turn and writes no usage row, so it can enter
    neither the window nor the share — the invariant must read a routine identically whether the
    fires between its measured runs were skipped or never scheduled. Pinned because the opposite
    was inferred from the outside: a reader counted a routine's last five run DIRECTORIES, three
    of them skips, against a share only its measured runs could produce, and concluded the
    invariant penalises the one gate on the fleet that has ever refused a fire. The arithmetic
    was already right; the sentence that said `runs` is what invited it, so this holds both."""
    home = tmp_path / "routines"
    d = home / "r"
    d.mkdir(parents=True)
    rows = [_row(i + 1, 0.4) for i in range(overhead_reading.MIN_RUNS)]
    write_usage_stream(home, rows)
    before = overhead_reading.reading(home, "r")
    # Three gate-skipped fires, exactly as the daemon leaves them: a gate.json and a status.json
    # with `outcome: skipped` and turn 0, no transcript — and therefore no usage row, which is
    # the whole reason they cannot be counted.
    for n in range(3):
        skip = d / "runs" / f"2026101{n}-040000"
        skip.mkdir(parents=True)
        (skip / "gate.json").write_text(
            json.dumps({"version": 1, "decision": "skip", "reason": "Nothing to do"}),
            encoding="utf-8")
        (skip / "status.json").write_text(
            json.dumps({"run_id": f"r:2026101{n}-040000", "state": "finished", "turn": 0,
                        "outcome": "skipped", "usage": {"in": 0, "out": 0}}), encoding="utf-8")
    # RECOMPUTED, not the cached value: the fold is memoized on the stream's fingerprint, and
    # the skips do not touch the stream — so without this reset the equality would hold for the
    # memo's reason rather than the invariant's, and prove nothing.
    memo.reset()
    after = overhead_reading.reading(home, "r")
    assert after == before, "a gate-skipped fire moved a reading it writes no row for"
    assert len(after["runs"]) == overhead_reading.MIN_RUNS
    # And the sentence every reader of this invariant sees says which runs those are, because
    # that is what the inference above turned on.
    assert f"last {overhead_reading.MIN_RUNS} MEASURED runs" in overhead_reading.describe(after)
    assert "MEASURED" in finish_digest.digest_section(d)
