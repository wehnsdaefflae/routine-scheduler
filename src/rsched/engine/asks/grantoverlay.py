"""The run's grant OVERLAY on disk — allowed/denied now, the once-armed subset, a decision's
extra datum — so "for this run" means the whole RUN, not one process of it.

A conversation is one run whose every reply is a resumed leg in a fresh process; with the
overlay held only in memory, each reply started empty and re-asked for the folders the person
had just allowed. The file lives in the run's OWN dir: a resumed leg of the same run restores
it, a new run (a new run dir) starts empty, and a child's `sub/<n>` dir never shares it.
`requests.rebuild_policy` — the one seam every overlay change passes through — saves it;
`construct` restores it before the first policy is built.
"""

from __future__ import annotations

from rsched.core.paths import atomic_write_json, read_json

OVERLAY_FILE = "grants-now.json"


def save(ctx) -> None:
    """Write the overlay as it stands now (a spent once-grant is already gone from it)."""
    atomic_write_json(ctx.run_dir / OVERLAY_FILE, {
        "granted": sorted(ctx.granted_now),
        "denied": sorted(ctx.denied_now),
        "once": sorted(ctx.granted_once),
        "args": dict(ctx.grant_args),
    })


def restore(ctx) -> None:
    """Fold a saved overlay back into the run context; a fresh run has none and keeps empty."""
    saved = read_json(ctx.run_dir / OVERLAY_FILE, None)
    if not isinstance(saved, dict):
        return
    ctx.granted_now |= {str(e) for e in saved.get("granted") or []}
    ctx.denied_now |= {str(e) for e in saved.get("denied") or []}
    ctx.granted_once |= {str(e) for e in saved.get("once") or []} & ctx.granted_now
    ctx.grant_args.update({str(k): str(v) for k, v in (saved.get("args") or {}).items()})
