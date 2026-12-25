"""WRITING a reminder down: this routine's own store, the library's file and its commit, and the
two writes into a store it does not own alone — a holder's disposal of a foreign hook, a
curator's disposal of another routine's row. Each write is mirrored into the hook stream after
it lands. Whether an op may be made at all is `ops.py`'s question, bar a curation's.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.ids import now_iso
from rsched.git import libgit
from rsched.reminders import curated, dead, store
from rsched.reminders.store import Reminder

from . import mirror

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop


def persist(loop: EngineLoop, reminder: Reminder, message: str) -> None:
    """Write ONE reminder to the store its scope names — the local file (rewritten whole, it is
    small and single-writer) or its own file in the library, committed like any library write.
    """
    if reminder.scope == "global":
        home = loop.ctx.server.reminders_home
        home.mkdir(parents=True, exist_ok=True)
        curated.write_global(home, reminder)
        commit(loop, message, reminder)
    else:
        save_local(loop)
    mirror.reminder_written(loop, reminder)


def remove(loop: EngineLoop, target: Reminder) -> bool:
    """DELETE one reminder of this routine's own, from the live set and its store. False, with
    nothing changed, when the library's file would not go: the reminder is still in force.

    Only a LOCAL deletion is mirrored: a global one is recorded by the library commit the
    caller makes, and a `self`-addressed row would claim one routine's view of a shared store.
    """
    home = loop.ctx.server.reminders_home
    if (target.scope == "global" and not curated.delete_global(home, target.id)
            and curated.global_path(home, target.id).exists()):
        return False
    loop.reminders.drop(target.id)
    if target.scope != "global":
        save_local(loop)
        mirror.reminder_removed(loop, target)
    return True


def dispose(loop: EngineLoop, target: Reminder, disposition: str) -> str:
    """Record what this routine, its HOLDER, decided about a foreign hook. Returns what was
    actually applied, or "" when the row is no longer in the store.
    """
    applied = store.dispose(loop.ctx.routine.dir, target.id, disposition, loop.ctx.run_id)
    if applied:
        mirror.reminder_disposed(loop, target, applied)
    return applied


def curate(loop: EngineLoop, op: dict, slug: str, rid: str, verb: str) -> str:
    """The CURATOR's disposal of one row in ANOTHER routine's store — the note the curating run
    reads back, never an exception: a refused disposal is not a failed turn.

    `dead` is preferred: it stops the row firing and keeps its tally, the evidence a pattern was
    too broad. The owner need not be enabled, because a disabled routine never reads the report
    that would otherwise ask it. The authority is the `reminders: global` dial.
    """
    ctx = loop.ctx
    act = "marked dead" if verb == "dead" else "deleted"
    if ctx.depth > 0:
        return (f"sub-workflows cannot have a row in another routine's store {act} — it "
                "changes a routine nobody in this tree supervises; say so in your summary")
    if (grants := ctx.grants) is not None and (denial := grants.reminder_denial("global")):
        return (f"{rid} is a row in {slug}'s own store, so nothing was {act} — curating "
                f"another routine's rows is the same grant as writing the shared store: "
                f"{denial}")
    if not slug:
        return (f"`op={verb}` names no `target`, so there is no store to curate — your own "
                "reminder is deleted with `op=delete` and no target")
    target_dir = Path(ctx.server.routines_home) / slug
    if not target_dir.is_dir():
        return f"no routine '{slug}' is installed — nothing was {act}"
    reason = str(op.get("description") or "")
    if verb == "delete":
        return _curate_delete(loop, target_dir, slug, rid, reason)
    marked = dead.annotate(target_dir, rid, by=ctx.routine.slug, reason=reason,
                           at=now_iso())
    if marked is None:
        return (f"{slug} does not hold a reminder {rid!r} — nothing was marked dead; the ids "
                "are the rows of that routine's own store")
    mirror.reminder_curated(loop, marked, slug, "dead")
    # A row retired from THIS run's own store leaves the live set too: the dead filter runs
    # only when the live set is formed, so the cached row would otherwise keep holding actions.
    if slug == ctx.routine.slug:
        loop.reminders.drop(rid)
    counts = " / ".join(f"{n} {f}" for f, n in (marked.get("stats") or {}).items() if n)
    return (f"{dead.line(rid, marked[store.DEAD_KEY])} — it fires no more in "
            f"{slug}'s runs and its tally is kept ({counts or 'no fires recorded'})")


def _curate_delete(loop: EngineLoop, target_dir: Path, slug: str, rid: str, reason: str) -> str:
    """Remove a row outright, for one whose tally says nothing worth keeping — a branch of its
    own because it DESTROYS evidence, and the note says so.
    """
    live, gstats = store.load_local(target_dir)
    if (row := store.find(live, rid)) is None:
        return (f"{slug} does not hold a reminder {rid!r} — nothing was deleted; the ids are "
                "the rows of that routine's own store")
    store.save_local(target_dir, [r for r in live if r.id != rid], gstats)
    dead.forget(target_dir, rid)      # the row is gone; its annotation goes with it
    mirror.reminder_curated(loop, row.as_record(), slug, "remove")
    return (f"{rid} deleted from {slug}'s store ({reason or 'no reason given'}) — its tally "
            f"went with it; `op=dead` keeps a tally that is still evidence")


def save_local(loop: EngineLoop) -> None:
    """Rewrite the local store: DEFINITIONS from memory, TALLIES from disk.

    `store.record` is the only tally writer, so DISK owns stats; this run's ops change the
    definitions, so MEMORY owns those (an in-memory `Reminder` never sees the increments).
    MUTED rows are kept from disk: a mute drops a foreign hook from this run's live set without
    destroying its owner's definition.
    """
    on_disk, gstats = store.load_local(loop.ctx.routine.dir)
    tallies = {r.id: r.stats for r in on_disk}
    live = loop.reminders.live
    live_ids = {r.id for r in live}
    merged = [replace(r, stats=tallies[r.id]) if r.id in tallies else r for r in live]
    merged += [r for r in on_disk if r.disposition == "mute" and r.id not in live_ids]
    store.save_local(loop.ctx.routine.dir, merged, gstats)


def commit(loop: EngineLoop, message: str, reminder: Reminder) -> None:
    """Commit a global reminder's file in the library, like any other library write."""
    libgit.commit(loop.ctx.server.libraries_home, message,
                  routines_home=loop.ctx.server.routines_home,
                  paths=[curated.global_rel(reminder.id)])
