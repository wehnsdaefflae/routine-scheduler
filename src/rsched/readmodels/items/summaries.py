"""A run's finish summary as an ITEM — the last thing each routine told you.

Operator order 2026-09-05: "make summaries be messages to the user that surface on the messages
subpage and remove the summary subpage". A finish summary IS a message — it is the one text a
routine writes for a person to read — and it had a page of its own that nothing else linked to,
while the Messages page next door already was the index of everything the instance has to say.

So this is a read model, not a store. It shapes what `registry.scan` already carries into the
same dict `readmodels/items/items.py` produces, and `api_items` merges the two before filtering.
Kept in its own module for two reasons: items.py is at the ~350-line house cap, and its four inputs
are the maintenance record (`report.json`, the changelog, the answered markers, the reports ledger)
— a run's summary is a fifth source of a completely different kind, and folding it in would blur
what that module is the authority on.

Two shape decisions worth keeping:

- **The id is the RUN id** (`<slug>:<ts>`), not a new `S<n>` namespace. There is no counter, no
  ledger and no writer to own one — and an `S1` would read like the ids a finish's accounting
  carries (`d1 met: …`, `g1 distance: …`).
- **Latest per routine, not every run.** The read-marker is a WATERMARK (`{slug: newest run
  seen}`), which only works while one row per routine is shown; 31 rows of 1.6–4.6 KB is also the
  difference between a page and 1.7 MB of scrollback.

`status` reuses the existing vocabulary rather than forking it (docs/items.md is explicit that a
synonym forks it): `open` while unread, `settled` once dismissed. That is what makes the page's
existing `status=open,in_progress` default land exactly on unread summaries, reproducing the old
page's Unread-by-default behaviour with no new machinery.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, file_lock, read_json
from rsched.core.stamps import instant
from rsched.runs import registry, runindex

#: The watermark store — kept at its old path, shape and meaning. Renaming it would have bought a
#: one-shot migration for no benefit; nothing else reads or writes it.
READ_MARKER = Path(".control") / "summary-read.json"


def read_marker_path(routines_home: Path) -> Path:
    return routines_home / READ_MARKER


def _read_map(routines_home: Path) -> dict:
    data = read_json(read_marker_path(routines_home))
    return data if isinstance(data, dict) else {}


def _update_map(routines_home: Path, edit: Callable[[dict], int]) -> int:
    """Apply `edit` to the read-marker map under the file's lock and write it back when `edit`
    reports a change (a count). The two writers below are read-modify-writes of one shared
    file on worker threads: two "mark read" clicks at once each read the same map, and the
    second write resurrected the first card as unread.
    """
    path = read_marker_path(routines_home)
    with file_lock(path.with_name(f".{path.name}.lock")):
        read_map = _read_map(routines_home)
        changed = edit(read_map)
        if changed:
            atomic_write_json(path, read_map)
    return changed


def first_with_summary(runs: Iterable[registry.RunInfo]) -> registry.RunInfo | None:
    """THE policy, over any newest-first sequence of runs: the first that actually carries a
    summary (a still-running or summary-less run is not a "latest finish message"), falling
    back to the newest run of any state so a fresh routine still shows a row.

    Taking an ITERABLE rather than a catalog entry is what lets the caller choose what the scan
    costs: `latest_with_summary` hands it runs read lazily, newest first, so it stops at the
    first that answers — normally the newest or the one behind it — while `web/playbook_offer`
    hands it the runs it already holds. One policy either way; two spellings of it would be two
    answers to "which run do we show" waiting to drift apart.
    """
    newest: registry.RunInfo | None = None
    for r in runs:
        if newest is None:
            newest = r
        if (getattr(r, "summary", "") or "").strip():
            return r
    return newest


def latest_with_summary(info: registry.RoutineInfo) -> registry.RunInfo | None:
    """`first_with_summary` over this routine's runs, READ AS THE SCAN GOES — so finding the
    newest run with a finish message costs the one or two runs it takes, not the whole index.
    Reading a run reads its `result.md`, and that prose is the larger half of what cataloguing
    a `runs/` tree costs (F1049).
    """
    return first_with_summary(runindex.runs_newest_first(info.cfg.dir, info.slug))


def _recency(run: registry.RunInfo) -> datetime:
    """When the run last moved, as an instant: status.json's `updated` (the host's local time
    with its offset), else its start — the run-ts, UTC by contract. As TEXT the two forms do
    not even interleave: a compact run-ts sorts above every ISO stamp, so a routine whose newest
    run never wrote a status floated to the top of the page however old that run was.
    """
    return (instant(run.updated) or registry.parse_run_ts(run.ts)
            or datetime.min.replace(tzinfo=UTC))


def build(server: ServerConfig) -> list[dict]:
    """One item-shaped row per routine that has ever run, newest first."""
    read_map = _read_map(server.routines_home)
    rows: list[tuple[datetime, dict]] = []
    for slug, info in registry.scan(server).items():
        last = latest_with_summary(info)
        if last is None:
            continue
        rows.append((_recency(last), {
            "id": last.run_id,
            "type": "summary",
            # `open` = unread, `settled` = dismissed. A summary is never in_progress, addressed
            # or dropped: nobody works on it, they read it.
            "status": "settled" if read_map.get(slug) == last.run_id else "open",
            "title": info.cfg.name or slug,
            "detail": last.summary or "",
            "origin": {"routine": slug, "run_id": last.run_id, "ts": last.ts, "commit": ""},
            "addressed": [], "evidence": [], "refs": [],
            "archive_only": False,
            # what the run itself concluded, so the card can say more than "it ran"
            "outcome": last.outcome or "",
            "run_state": last.state,
            # what it produced, as links on the card (engine/finish/deliverables.py collected them)
            "deliverables": last.deliverables,
            "updated": last.updated or last.ts,
        }))
    rows.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in rows]


def mark_read(routines_home: Path, run_id: str, *, read: bool) -> str:
    """Dismiss (or un-dismiss) the summary identified by its RUN id. Returns the slug.

    The store is keyed by slug because it is a watermark: marking a run read means "I have seen
    this routine up to here", so a newer run resurfaces on its own without anything clearing the
    old marker.
    """
    slug = run_id.split(":", 1)[0]

    def mark(read_map: dict) -> int:
        if read:
            read_map[slug] = run_id
        else:
            read_map.pop(slug, None)
        return 1

    _update_map(routines_home, mark)
    return slug


def mark_all_read(routines_home: Path, server: ServerConfig) -> int:
    """Dismiss every currently-shown summary at once. Returns how many were newly dismissed.

    Carried across from the old page, where it exists because of a shipped finding (F303): with
    one row per routine and no bulk action, clearing a backlog was 31 clicks.
    """
    shown = {row["origin"]["routine"]: row["id"] for row in build(server)}

    def mark_all(read_map: dict) -> int:
        stale = {slug: rid for slug, rid in shown.items() if read_map.get(slug) != rid}
        read_map.update(stale)
        return len(stale)

    return _update_map(routines_home, mark_all)
