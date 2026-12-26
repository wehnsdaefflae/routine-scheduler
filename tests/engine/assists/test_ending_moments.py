"""The two moments with no model left to tell: `run-end`, once a run's result is written, and
`restart`, fired by a daemon exiting under a live run. Both leave their line in `state/notes.md`,
whose tail the next leg's state digest renders, and neither may fail the ending it comments on."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from assist_builders import assist_rule, declared, hold_rule, moment_loop
from rsched.engine.assists import assist, predicates, restart_hook
from rsched.engine.assists.predicates import children_killed_at_end, work_cut_by_daemon_exit
from rsched.engine.memory import notes
from rsched.reminders import assist_stats

RULE = "evidence-discipline"
LINE = "the daemon went down while this run was mid-work"


def _ending(killed: int = 2) -> dict:
    return {"status": "ok", "killed": killed, "run_id": "r1"}


def _ends(tmp_path):
    """A loop whose run ends holding the run-end assist."""
    return moment_loop(tmp_path, declared(RULE, "children-killed-at-end",
                                          "their work is on disk; read it before re-issuing"))


def _run(routine_dir: Path, *, state: str = "running", turn: int = 7) -> SimpleNamespace:
    """A live run as the runner tracks it, with the status file the hook reads."""
    run_dir = routine_dir / "runs" / "20261031-140002"
    run_dir.mkdir(parents=True)
    (run_dir / "status.json").write_text(json.dumps({"state": state, "turn": turn}),
                                         encoding="utf-8")
    return SimpleNamespace(slug=routine_dir.name, run_id=f"{routine_dir.name}:20261031-140002",
                           run_ts="20261031-140002", run_dir=run_dir)


def _server(library: Path) -> SimpleNamespace:
    return SimpleNamespace(rules_home=library / "rules", libraries_home=library,
                           routines_home=library.parent / "routines")


@pytest.fixture
def server(tmp_path):
    """A library whose `RULE` declares the restart assist."""
    made = _server(tmp_path / "library")
    assist_rule(made, RULE, "restart", "work-cut-by-daemon-exit", LINE)
    return made


@pytest.fixture
def make_holder(make_routine):
    """Makes a routine that holds `RULE`."""
    def make(slug: str) -> Path:
        routine_dir = make_routine(slug)
        hold_rule(routine_dir, [RULE])
        return routine_dir
    return make


def _explodes(monkeypatch, name: str) -> None:
    """The predicate `name` raises whenever it is asked."""
    monkeypatch.setitem(predicates.PREDICATES, name, predicates.Predicate(
        moment=predicates.PREDICATES[name].moment, check=lambda _s: 1 / 0,
        describes="always explodes"))


@pytest.mark.parametrize(("ending", "fires"), [
    (_ending(0), False), (_ending(1), True), (_ending(4), True), (None, False), ("2", False)])
def test_a_child_still_running_at_the_end_is_worth_a_line(ending, fires):
    """A child killed at its parent's finish leaves work on disk nobody reported, which the next
    run would otherwise discard."""
    assert children_killed_at_end(SimpleNamespace(ending=ending)) is fires


@pytest.mark.parametrize(("restart", "fires"), [
    ({"state": "running"}, True), ({"state": "starting"}, True),
    ({"state": "waiting_user"}, False), ({"state": "paused"}, False), ({"state": "queued"}, False),
    (None, False), ("running", False)])
def test_only_work_in_progress_is_cut_by_a_daemon_exit(restart, fires):
    """A run parked on a question was waiting for a person, and lost nothing."""
    assert work_cut_by_daemon_exit(SimpleNamespace(restart=restart)) is fires


def test_a_line_fired_at_run_end_is_in_the_notes_the_next_run_reads(tmp_path):
    """One ending, one line: a resumed leg that ends again does not write it twice."""
    loop = _ends(tmp_path)
    assist.at_run_end(loop, _ending())
    assist.at_run_end(loop, _ending())
    carried = notes.tail(tmp_path, lines=50)
    assert carried.count("their work is on disk") == 1
    assert f"RULE {RULE}" in carried and "run-end" in carried


def test_an_ending_with_nothing_to_say_writes_no_notes_file(tmp_path):
    """Neither an ending the check passes over nor a run whose rules declare nothing."""
    assist.at_run_end(_ends(tmp_path), _ending(killed=0))
    assist.at_run_end(moment_loop(tmp_path), _ending())
    assert not (tmp_path / "state" / "notes.md").exists()


def test_a_check_that_raises_cannot_break_the_ending(tmp_path, monkeypatch):
    """Here a raising hook would turn a run that succeeded into a failed one."""
    _explodes(monkeypatch, "children-killed-at-end")
    assist.at_run_end(_ends(tmp_path), _ending())
    assert notes.tail(tmp_path) == ""


def test_every_run_cut_by_a_daemon_exit_gets_its_own_line(make_holder, server):
    """A reader can tell a hook's line from the run's own, and each fire is counted for the
    routine, which is how an assist that never fires shows up."""
    one, two = make_holder("one"), make_holder("two")
    assert restart_hook.at_daemon_exit(server, [_run(one), _run(two)], "SIGTERM") == 2
    for routine_dir in (one, two):
        carried = notes.tail(routine_dir)
        assert LINE in carried and f"RULE {RULE}" in carried and "hook restart" in carried
        assert assist_stats.read(routine_dir)[f"{RULE}/m"]["fires"] == 1


def test_a_daemon_exit_tells_nothing_to_a_run_it_does_not_concern(
        make_holder, make_routine, server, tmp_path):
    """A parked run, a routine that does not hold the rule, and a rule that declares nothing."""
    parked, unheld, bare = make_holder("parked"), make_routine("unheld"), make_holder("bare")
    hold_rule(unheld, ["git-checkpoint"])
    assert restart_hook.at_daemon_exit(
        server, [_run(parked, state="waiting_user"), _run(unheld)], "SIGTERM") == 0
    silent = _server(tmp_path / "bare-library")
    silent.rules_home.mkdir(parents=True)
    (silent.rules_home / f"{RULE}.md").write_text(
        f"---\ntags: [reporting]\n---\n# rule: {RULE} — s\n", encoding="utf-8")
    assert restart_hook.at_daemon_exit(silent, [_run(bare)], "SIGTERM") == 0
    assert [notes.tail(d) for d in (parked, unheld, bare)] == ["", "", ""]


def test_a_check_that_raises_cannot_fail_the_shutdown(make_holder, server, monkeypatch):
    """Nothing is left to catch an exception there."""
    _explodes(monkeypatch, "work-cut-by-daemon-exit")
    routine_dir = make_holder("boom")
    assert restart_hook.at_daemon_exit(server, [_run(routine_dir)], "SIGTERM") == 0
    assert notes.tail(routine_dir) == ""


def test_an_unreadable_run_does_not_cost_the_others_their_line(make_holder, server, tmp_path):
    """The exit happens once, so one run's broken state is stepped over."""
    good = make_holder("good")
    broken = SimpleNamespace(slug="x", run_id="x:1", run_ts="20261031-140002",
                             run_dir=tmp_path / "nope" / "runs" / "20261031-140002")
    assert restart_hook.at_daemon_exit(server, [broken, _run(good)], "SIGTERM") == 1
    assert LINE in notes.tail(good)
