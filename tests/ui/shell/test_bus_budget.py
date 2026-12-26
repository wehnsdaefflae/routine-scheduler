"""What a live refresh may cost the daemon: a bus event is answered by reading only what that event
can change, and a timer rests while nobody can see its result."""

from __future__ import annotations

import re

import pytest

from ui_helpers import bus_event, elapse, round_trip, watch_requests

#: What is counted: every request but three that no event triggers, the periodic backstops of the
#: page's frame (the model-call dock's reconcile, the daemon lamp) and the page's report on its own
#: slow requests.
COUNTED = re.compile(r"/api/(?!llm-tasks|status$|ui-trace)")
LLM_TASKS = re.compile("/api/llm-tasks")

DEBOUNCES_MS = 3000      # over every debounce between an event and the read it causes

#: One route per view that listens to the bus, with what stands there once it is mounted.
VIEWS = [
    ("#/questions", ".q-group-head, .empty, .q-count"),
    ("#/routines", "table.list, .grid, .empty"),
    ("#/conversations", ".conv-new textarea"),
    ("#/help", "#view h1"),
    ("#/changes", "[data-unmeasured], #sec-releases"),
    ("#/changes/uir", ".dev-none, table.chg-table"),
]


def _mounted(ui, page, route: str, ready: str) -> None:
    """Open `route` under the page's own clock and wait until its mount reads are answered."""
    page.clock.install()
    page.goto(f"{ui.url}/{route}")
    page.wait_for_selector(ready, state="attached")
    page.wait_for_load_state("networkidle")


@pytest.mark.parametrize(("route", "ready"), VIEWS)
def test_a_storm_of_model_call_events_reads_nothing(ui, ui_page, route, ready):
    """BUDGET 0. These events come several times a second while a run works and carry all they have
    to say, so a view that read anything on them would be the daemon's busiest client."""
    ui.seed_run("uir", "20260714-070000", "running")
    _mounted(ui, ui_page, route, ready)
    seen = watch_requests(ui_page, COUNTED)
    for i in range(20):
        bus_event(ui_page, "llm_task" if i % 2 else "llm_process", id=f"t{i}", status="running")
    elapse(ui_page, DEBOUNCES_MS)
    assert not seen, f"{route} asked the daemon for {seen} on llm_task/llm_process events"


def test_a_finished_run_reads_the_routine_detail_once(ui, ui_page):
    """BUDGET 1. The header's chip, the next fire and the runs table all move when the routine's own
    run ends, and one read of its detail serves the three."""
    _mounted(ui, ui_page, "#/routine/uir", ".rgroup-head")
    seen = watch_requests(ui_page, COUNTED)
    bus_event(ui_page, "run_finished", run_id="uir:20260714-070000", state="finished")
    elapse(ui_page, DEBOUNCES_MS)
    detail = [u for u in seen if u.split("?")[0].endswith("/api/routines/uir")]
    assert len(detail) == 1, f"one run_finished read the detail {len(detail)} times: {seen}"


def test_a_reconnect_does_not_reread_the_heaviest_endpoints(ui, ui_page):
    """BUDGET 0 for the week's schedule. A `reconnect` says that anything may have moved, but the bus
    reconnects on a backoff while the daemon restarts, so a full load would run its heaviest read
    while the daemon is coldest. What is configured does not move by the minute; the run states do,
    and still catch up."""
    _mounted(ui, ui_page, "#/routines", "table.list, .grid, .empty")
    seen = watch_requests(ui_page, COUNTED)
    bus_event(ui_page, "reconnect")
    elapse(ui_page, DEBOUNCES_MS)
    heavy = [u for u in seen if "/schedule/week" in u]
    assert not heavy, f"a fresh reconnect re-read the config-shaped endpoints: {heavy}"
    assert any("/api/routines" in u for u in seen), f"the run states did not catch up: {seen}"


def test_the_model_call_docks_reconcile_rests_in_a_hidden_tab(ui, ui_page):
    """BUDGET 0 while hidden, 1 on return. The dock's periodic read is for a dock somebody can see;
    shown again, it catches up at once and not at the next tick."""
    ui_page.add_init_script("""(() => {
      window.__hidden = false;
      Object.defineProperty(Document.prototype, "hidden", { get: () => window.__hidden });
    })()""")
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    seen = watch_requests(ui_page, LLM_TASKS)
    elapse(ui_page, 11_000)
    assert seen, "a visible tab never reconciled the dock, so its rest would prove nothing"

    ui_page.evaluate("window.__hidden = true")
    seen.clear()
    elapse(ui_page, 35_000)
    assert not seen, f"a hidden tab reconciled the dock: {seen}"

    ui_page.evaluate("""() => { window.__hidden = false;
                               document.dispatchEvent(new Event("visibilitychange")); }""")
    round_trip(ui_page)
    assert len(seen) == 1, f"coming back did not catch up exactly once: {seen}"
