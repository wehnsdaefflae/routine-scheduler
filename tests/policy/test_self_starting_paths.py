"""Nothing starts a run but the schedule, a configured trigger or a person's click, and everything
the daemon starts by itself owes the global pause a check. A new way to start a run fails here
until it is listed, with the test that holds what the pause does to it.
"""

from __future__ import annotations

import ast

from rsched.daemon.background.detached import DetachedManager
from rsched.scheduling import pause
from tree_index import ROOT, SRC, Parsed, over

#: Methods that start a run, or arm the chain that will.
STARTERS = frozenset({"fire", "resume", "resume_terminal", "arm"})
OWNERS = ("runner", "lane_runs", "self")

TICK = "tests/daemon/test_paused_ticks.py::"
MISSED = "tests/daemon/test_missed_fires.py::"
LEGS = "tests/daemon/reap/test_automatic_legs.py::"
HELD = "tests/daemon/background/test_global_pause.py::"
ONCE = "tests/daemon/managers/test_one_shots.py::"

#: Every start the daemon makes by itself, `module::function`, each with the word for it in the
#: list `scheduling/pause.py` keeps, and the test of what the pause does to it.
LISTED = {
    "daemon/scheduler.py::_fire_due_routines":
        ("scheduled fire", MISSED + "test_a_fire_due_under_a_pause_is_recorded_and_not_made_up_on_resume"),
    "daemon/scheduler.py::_arm_due_lanes":
        ("scheduled fire", MISSED + "test_a_fire_due_under_a_pause_is_recorded_and_not_made_up_on_resume"),
    "daemon/lane_chains.py::_fire_next":
        ("member of a lane", TICK + "test_the_next_member_of_a_chain_in_flight_waits_for_the_pause_to_lift"),
    "daemon/managers/triggers.py::_fire":
        ("trigger intake", TICK + "test_a_spooled_trigger_event_waits_for_the_pause_to_lift"),
    "daemon/managers/schedule_once.py::_fire":
        ("one-shot", ONCE + "test_a_request_due_while_paused_is_skipped_and_a_later_one_kept"),
    "daemon/background/detached.py::_materialize_and_fire":
        ("background task's start", HELD + "test_pause_holds_detached_intake"),
    "daemon/background/delivery.py::_wake_owner":
        ("wake", HELD + "test_pause_delivers_the_finished_task_but_holds_the_wake"),
    "daemon/reap/resume.py::resume_for_stranded":
        ("stranded-message wake", LEGS + "test_a_pause_holds_the_stranded_wake_and_keeps_the_message"),
    "daemon/reap/resume.py::resume_after_restart":
        ("restart re-open", "tests/daemon/reap/test_restart_resume.py::test_a_global_pause_holds_the_restart_resume"),
    "daemon/runner_reap.py::retry_sigkilled":
        ("SIGKILL retry", LEGS + "test_a_kernel_killed_run_is_retried_in_place_exactly_once"),
}
#: Starts that are not the daemon's own: the runner's one call of itself, and a run arming a lane
#: a person asked for.
ON_REQUEST = {"daemon/runner.py::resume_terminal", "engine/actions/manage_lane.py::handle_manage_lane"}


@over(SRC)
def _starts(parsed: Parsed) -> set[str]:
    """`module::function` of each call that starts a run."""
    found: set[str] = set()

    def visit(node: ast.AST, function: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = function or node.name             # the outermost: a leg is a closure
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in STARTERS
                and ast.unparse(node.func.value).endswith(OWNERS)):
            found.add(f"{parsed.rel.removeprefix('src/rsched/')}::{function}")
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(parsed.tree, "")
    return found


def test_every_start_outside_the_web_routes_is_listed():
    """A route is a person's click; whatever else starts a run is the scheduler's own doing."""
    starts = {start for found in _starts().values() for start in found
              if not start.startswith("web/")}
    assert starts == LISTED.keys() | ON_REQUEST


def test_each_listed_start_is_named_by_the_pause_and_held_by_a_test():
    said = " ".join((pause.__doc__ or "").split())
    for start, (word, test) in LISTED.items():
        assert word in said, f"scheduling/pause.py does not say what it does to {start}"
        path, name = test.split("::")
        assert f"def {name}(" in (ROOT / path).read_text(encoding="utf-8"), test


def test_the_pause_over_a_detached_task_is_documented_phase_by_phase():
    assert "paus" in (DetachedManager.tick.__doc__ or "").lower()
    doc = (ROOT / "docs/background-tasks.md").read_text(encoding="utf-8")
    section = doc.partition("## What the global pause holds")[2].partition("\n## ")[0]
    for phase in ("intake", "wake", "deliver"):
        assert phase in section, phase
