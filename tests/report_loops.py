"""A loop that files reports, and the reader of the rows it filed."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import bare_routine
from rsched.messages.reports.reports import (
    read_reports,
    reports_path,
)


def _loop(tmp_path, *, slug="some-routine", run_id="some-routine:20260726-020000"):
    home = tmp_path / "routines"
    home.mkdir(parents=True, exist_ok=True)
    bare_routine(home, slug)
    # F621: a report carrying `options` ALSO files a decision record, through the same
    # `interact` seam an ask_user uses — so the ctx carries what that seam reads: the
    # routine's own dir (where a person reads the record), the run_ts the record is stamped
    # and linked back with, the transcript the asking is recorded in, and the churn counter.
    events: list[tuple[str, dict]] = []
    ctx = SimpleNamespace(server=SimpleNamespace(routines_home=home),
                          routine=SimpleNamespace(slug=slug), run_id=run_id,
                          reports_open=[], root_routine_dir=home / slug,
                          run_ts=run_id.split(":")[-1], turn=3, asks_deferred=0,
                          transcript=SimpleNamespace(
                              event=lambda kind, payload: events.append((kind, payload))))
    return SimpleNamespace(ctx=ctx, events=events), home


def _rows(home):
    return read_reports(reports_path(home))
