"""A settings accept pressed while a run is active: refused, but HELD, so the person need not click
again. `drains` replays it when the run ends.

It is refused because an accept is one document over several files and a live run keeps the config
it booted with: half an accept would be neither the old settings nor the new. The record itself is
`settings/pending_accepts.py`'s.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

from rsched.config import ServerConfig
from rsched.core.ids import parse_run_id
from rsched.runs import registry
from rsched.settings import fields, pending_accepts

from .busy import run_is_active
from .lookup import find_routine


def hold_or_refuse(app: FastAPI, info: registry.RoutineInfo, *, changes: dict,
                   pattern: str | None, base: dict) -> None:
    """While a run is active: persist the accept and raise the 409 that says when it can land.
    Returns when the routine is idle, and the caller applies the accept now.

    `base` is what each changed field held when the accept was pressed; the replay expires the
    accept if one of them has moved.
    """
    if not run_is_active(app, info):
        return
    ends = hold(app.state.server, info, changes=changes, pattern=pattern, base=base)
    words = _when_words(ends)
    raise HTTPException(409, f"{info.slug!r} is busy (a run is active) — your accept is held "
                             f"and waiting: it applies when the run ends"
                             + (f", expected by {words}" if words
                                else " (this routine's runs have no wall-clock limit)")
                             + ". You need not click again.")


def hold(server: ServerConfig, info: registry.RoutineInfo, *, changes: dict,
         pattern: str | None, base: dict) -> str | None:
    """Persist the accept against the routine's active run; that run's expected end, or None when
    it has no ceiling or is not known yet.
    """
    run = info.active_run
    ends = None
    if run is not None:
        try:
            _, started = parse_run_id(run.run_id)
        except ValueError:
            started = ""
        ends = pending_accepts.expected_end(started, info.cfg.budgets) if started else None
    pending_accepts.hold(server.routines_home, info.slug, changes=changes, pattern=pattern,
                         base=base, run_id=run.run_id if run is not None else "", ends=ends)
    return ends


def held(server: ServerConfig, slug: str) -> dict | None:
    """The held accept as the settings page carries it, or None.

    A change the stored settings already hold is dropped, and a record with nothing left to apply
    is cleared: an accept that landed must not go on claiming to wait.
    """
    home = server.routines_home
    rec = pending_accepts.read(home, slug)
    if rec is None:
        return None
    info = find_routine(server, slug)
    saved = fields.snapshot(info.cfg)
    left = {k: v for k, v in (rec.get("changes") or {}).items()
            if k in fields.BY_KEY and not fields.equal(k, saved.get(k), v)}
    switching = bool(rec.get("pattern")) and rec["pattern"] != info.cfg.pattern
    if not left and not switching:
        pending_accepts.clear(home, slug)
        return None
    labels = [fields.BY_KEY[k].label for k in sorted(left)]
    return {**rec, "changes": left, "labels": labels,
            "expected_end_words": _when_words(rec.get("expected_end"))}


def _when_words(ends: str | None) -> str:
    """The expected end as a person reads it, the date and `HH:MM`, or "" for none."""
    if not ends:
        return ""
    date, _, rest = ends.partition("T")
    return f"{date} {rest[:5]}" if rest else date
