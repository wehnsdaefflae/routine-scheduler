"""Deleting one of a routine's OWN reminders — the person's one lever over a rule the run writes
for itself without approval. A shared reminder is the library's, removed there.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from rsched.hooks import mirror as hookmirror
from rsched.reminders import store

from .busy import guard_not_active
from .lookup import routine_info, server_of

router = APIRouter(tags=["routines"])


@router.delete("/routines/{slug}/reminders/{rid}")
def delete_local_reminder(request: Request, slug: str, rid: str) -> dict:
    """Drop a local reminder and its tally, from the store and then from the hook stream.

    Refused while a run is active: the run holds its reminders in memory and would write the
    deleted one back. The stream is told because definitions are served from it — a deletion
    missing there keeps holding actions. That second write is best-effort, like every mirror
    write, and names no run: the console did this.
    """
    info = routine_info(request, slug)
    if not store.is_reminder_id(rid):
        raise HTTPException(400, f"not a reminder id: {rid!r}")
    guard_not_active(request, info)
    local, gstats = store.load_local(info.cfg.dir)
    gone = next((r for r in local if r.id == rid), None)
    if gone is None:
        raise HTTPException(404, f"{slug} has no local reminder {rid!r}")
    kept = [r for r in local if r.id != rid]
    store.save_local(info.cfg.dir, kept, gstats)
    hookmirror.record_reminder(server_of(request).routines_home, record=gone.as_record(),
                               routine=slug, run_id="", disposition="remove")
    return {"ok": True, "remaining": len(kept)}
