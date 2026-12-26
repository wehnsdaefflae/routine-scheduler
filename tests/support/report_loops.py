"""A loop that files reports, and the reader of the rows it filed."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import bare_routine
from rsched.messages.reports.ledger import (
    read_reports,
    reports_path,
)


def report_loop(tmp_path, *, slug="some-routine", run_id="some-routine:20260726-020000"):
    """A loop stub whose routine exists on disk: (it, with the transcript `events` it recorded;
    the routines home)."""
    home = tmp_path / "routines"
    home.mkdir(parents=True, exist_ok=True)
    bare_routine(home, slug)
    # A report carrying `options` also files a decision record through the seam an ask_user uses,
    # so the ctx carries what that seam reads beside what a plain report needs.
    events: list[tuple[str, dict]] = []
    ctx = SimpleNamespace(server=SimpleNamespace(routines_home=home),
                          routine=SimpleNamespace(slug=slug), run_id=run_id,
                          reports_open=[], root_routine_dir=home / slug,
                          run_ts=run_id.split(":")[-1], turn=3, asks_deferred=0,
                          transcript=SimpleNamespace(
                              event=lambda kind, payload: events.append((kind, payload))))
    return SimpleNamespace(ctx=ctx, events=events), home


def report_rows(home):
    return read_reports(reports_path(home))


# The names these builders had; an importer still using one moves to the name on the right.
_loop = report_loop
_rows = report_rows
