"""A loop that files reports."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import bare_routine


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
