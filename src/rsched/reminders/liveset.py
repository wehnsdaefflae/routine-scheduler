"""The LIVE SET of reminders for one run: the routine's own, with their definitions folded from
the hook stream and their tallies read from its store, plus every curated one that reaches it.

Each field has ONE source. A local reminder's DEFINITION is the stream's — the one write path,
folded by id with the last row winning; its TALLY and a mute's run stamp are the store's, which
the stream cannot carry. Before a run is served a definition, the definition gets a row in the
store (`materialize_stream_only`): the store's mutators count, dispose and cap off the file.
"""

from __future__ import annotations

import logging
from pathlib import Path

from rsched.hooks import store as hookstore
from rsched.hooks.model import split_addressee
from rsched.permissions.capabilities import REMINDER_LEVELS

from . import curated, dead
from .store import Reminder, blank_stats, load_local, save_local

log = logging.getLogger(__name__)

#: The dial values at which the layer is on at all.
_ON_LEVELS = REMINDER_LEVELS[1:]
#: The disposal that takes a definition OUT of the fold. `mute` does not: a muted hook is still
#: a definition, kept for its owner to see.
_REMOVING = ("remove",)
#: A curator's `dead` is not a disposition of the record: the row keeps its own, and the
#: annotation lives in the store (`dead.py`) — so such a row changes nothing in the fold.
_ANNOTATING = ("dead",)


def definitions(routines_home: Path, routine: str = "") -> dict[str, dict]:
    """Every reminder DEFINITION the hook stream implies, by id — `{regex, description, kind,
    scope, reach, created_run, owner, disposition}`.

    `routine` narrows to the hooks one routine HOLDS: a hook is held by the routine it is
    addressed to (`self` meaning the origin's own future runs), never by the one that wrote
    the row. Ownership is set by the row that WROTE the definition; a holder's later
    disposition of a foreign hook inherits it, so disposing never transfers ownership.
    """
    out: dict[str, dict] = {}
    for hook in hookstore.read_hooks(routines_home):
        if hook.source != "reminder":
            continue
        origin = str(hook.origin.get("routine") or "")
        kind, name = split_addressee(hook.addressee)
        holder = origin if kind == "self" else name
        owner = "" if kind == "self" else origin
        if owner and owner == holder:
            # the holder acting on a row in its own store: the origin names who DISPOSED
            owner = str((out.get(hook.id) or {}).get("owner") or "")
        if routine and holder != routine:
            continue
        if hook.disposition in _REMOVING:
            out.pop(hook.id, None)
            continue
        if hook.disposition in _ANNOTATING:
            continue
        trigger = dict(hook.trigger)
        payload = dict(hook.payload)
        out[hook.id] = {"regex": str(trigger.get("regex") or ""),
                        "description": str(payload.get("description") or ""),
                        "kind": str(trigger.get("match") or ""),
                        "scope": str(payload.get("scope") or ""),
                        "reach": str(payload.get("reach") or ""),
                        "created_run": str(payload.get("created_run") or ""),
                        "owner": owner, "disposition": hook.disposition}
    return out


def _local_definitions(routines_home: Path, routine_dir: Path) -> dict[str, dict]:
    """The stream's definitions of this routine's OWN reminders. A curated one it holds is left
    out: that lives in the library store and is merged separately, and serving it here would
    copy a shared definition into a private file no curation reaches.
    """
    return {rid: d for rid, d in definitions(routines_home, routine_dir.name).items()
            if str(d.get("scope") or "local") == "local"}


def read_local(routines_home: Path, routine_dir: Path) -> tuple[list[Reminder], dict[str, dict]]:
    """This routine's own reminders (stream definitions, stored tallies) and its tally about
    curated ones — shaped like `store.load_local`. A reminder the store names that the stream
    does not is not served.
    """
    stored, gstats = load_local(routine_dir)
    by_id = {r.id: r for r in stored}
    out: list[Reminder] = []
    for rid, definition in _local_definitions(routines_home, routine_dir).items():
        held = by_id.get(rid)
        out.append(Reminder(
            id=rid,
            regex=str(definition.get("regex") or ""),
            description=str(definition.get("description") or ""),
            scope=str(definition.get("scope") or "local"),
            created_run=str(definition.get("created_run") or ""),
            stats=held.stats if held else blank_stats(),
            reach=str(definition.get("reach") or ""),
            kind=str(definition.get("kind") or "action"),
            owner=str(definition.get("owner") or ""),
            muted_run=held.muted_run if held else "",
            disposition=str(definition.get("disposition") or ""),
        ))
    return out, gstats


def materialize_stream_only(routines_home: Path, routine_dir: Path) -> list[str]:
    """Give every local definition the stream holds and the store does not a row in the
    routine's own store, with a blank tally; return the ids that gained one.

    Without the row, a run could hold a reminder it cannot count, dispose of or cap, because
    those writers read the file and never their own projection. Best-effort: a store that
    cannot be written leaves the ids unmaterialized and the run still starts.
    """
    try:
        stored, gstats = load_local(routine_dir)
        derived = _local_definitions(routines_home, routine_dir)
    except OSError:
        log.exception("reminder-hooks: materializing stream-only definitions raised")
        return []
    have = {r.id for r in stored}
    fresh = [(rid, d) for rid, d in derived.items() if rid not in have]
    if not fresh:
        return []
    rows = [*stored]
    for rid, d in fresh:
        rows.append(Reminder(
            id=rid, regex=str(d.get("regex") or ""),
            description=str(d.get("description") or ""),
            scope="local", kind=str(d.get("kind") or ""),
            reach=str(d.get("reach") or ""), owner=str(d.get("owner") or ""),
            created_run=str(d.get("created_run") or ""),
            disposition=str(d.get("disposition") or "keep"), stats=blank_stats()))
    try:
        save_local(routine_dir, rows, gstats)
    except OSError:
        log.exception("reminder-hooks: writing materialized stream-only definitions raised")
        return []
    return [rid for rid, _ in fresh]


def active(routine_dir: Path, reminders_home: Path, level: str,
           listed: list[str] | tuple[str, ...] = (), run_id: str = "",
           *, routines_home: Path | None = None) -> list[Reminder]:
    """The live set for one run: this routine's own reminders that are neither muted in
    `run_id` nor retired, plus every curated one that reaches it (universal, or named in
    `listed`), LOCAL OVERRIDING CURATED by (regex, kind). Empty when the layer is off.

    `routines_home` is where the hook stream lives; it defaults to `routine_dir.parent`, and
    the engine passes the configured one because a conversation's parent is not that home.
    """
    if level not in _ON_LEVELS:
        return []
    home = routines_home if routines_home is not None else routine_dir.parent
    materialize_stream_only(home, routine_dir)
    stored, gstats = read_local(home, routine_dir)
    local = dead.live(routine_dir, [r for r in stored if not r.muted_in(run_id)])
    seen = {(r.regex, r.kind) for r in local}
    return local + [g for g in curated.load_global(reminders_home, gstats)
                    if (g.regex, g.kind) not in seen
                    and (g.reach == "universal" or g.id in listed)]
