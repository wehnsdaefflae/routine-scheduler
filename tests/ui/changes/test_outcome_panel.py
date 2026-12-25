"""The Outcome panel of a routine's development view: what its declared measures moved, and what
each unit of progress cost (views/changes/outcome-panel.js)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from helpers import measured_run, write_usage_stream
from ui_helpers import configure

OUTCOME = {"principal": "the operator", "measures": [
    {"id": "sent", "label": "applications sent", "kind": "count", "better": "higher"},
    {"id": "open", "label": "open threads", "kind": "level", "better": "lower"}]}


def _runs(*readings: dict) -> list[dict]:
    """One run a day up to yesterday, each with its outcome reading."""
    first = datetime.now(UTC) - timedelta(days=len(readings))
    return [{**measured_run(i, slug="uir"), "ts": (first + timedelta(days=i - 1)).isoformat(),
             "outcome_measures": {"values": values}} for i, values in enumerate(readings, 1)]


def _cells(page, measure: str):
    return page.locator(f'tr[data-measure="{measure}"] td.num')


def test_a_measure_shows_what_it_moved_and_what_a_unit_cost(ui, ui_page):
    configure(ui, outcome=OUTCOME)
    write_usage_stream(ui.routines, _runs({"sent": 3, "open": 9}, {"sent": 5, "open": 4}))
    ui_page.goto(f"{ui.url}/#/changes/uir")
    expect(_cells(ui_page, "sent")).to_have_text(["+2", "4.00M"])      # 8M volume over two units
    expect(_cells(ui_page, "open")).to_have_text(["9 → 4", "—"])       # a level has no unit cost
    expect(ui_page.locator("#sec-outcome + .outcome-panel")).to_contain_text("for the operator")


def test_no_progress_is_said_only_of_a_count_read_twice(ui, ui_page):
    """One reading makes no change, so nothing is known of its progress; two equal readings made
    none, and only then is that said."""
    configure(ui, outcome=OUTCOME)
    write_usage_stream(ui.routines, _runs({"sent": 3, "open": 9}))
    ui_page.goto(f"{ui.url}/#/changes/uir")
    expect(_cells(ui_page, "sent")).to_have_text(["one reading", "—"])

    write_usage_stream(ui.routines, _runs({"sent": 3, "open": 9}, {"sent": 3, "open": 9}))
    ui_page.reload()
    expect(_cells(ui_page, "sent")).to_have_text(["0", "no progress"])


def test_a_window_no_run_of_which_was_measured_shows_no_volume(ui, ui_page):
    """The server sums unmeasured runs to 0, which would call the progress free."""
    configure(ui, outcome=OUTCOME)
    write_usage_stream(ui.routines, [{**run, "volume": None} for run in _runs(
        {"sent": 3, "open": 9}, {"sent": 5, "open": 4})])
    ui_page.goto(f"{ui.url}/#/changes/uir")
    expect(_cells(ui_page, "sent")).to_have_text(["+2", "—"])
    expect(ui_page.locator(".outcome-panel")).to_contain_text("— volume")
    expect(ui_page.locator(".outcome-panel")).to_contain_text("2 unmeasured")
