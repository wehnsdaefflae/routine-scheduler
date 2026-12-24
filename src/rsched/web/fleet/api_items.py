"""The Messages page's item index (`GET /api/items`): every finding, decision and report
with its status, purpose, origin and the changelog rows that addressed it (docs/items.md;
the page rename is D74 — the ids and the endpoint keep the item vocabulary).

Mostly the READ half; `api_audit` keeps the page's structured write channel (reviewer
feedback into the self-audit routine's inbox) and `api_messages` the free-form one, while the
write that lives HERE is about an item rather than addressed to a run: as a side effect of
SERVING the index, each item's origin stamp (firstseen.py — this handler is the one place
holding the whole merged id set, so it is that store's only writer; it adds an id it has never
seen and never moves one it has, F753). The GET also carries the report header the page shows —
the current window, the summary, the last self-audit run — which is why the old
`GET /api/audit` is gone rather than kept beside it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from rsched.core import memo
from rsched.items import firstseen, item_records
from rsched.items.item_records import SELF_AUDIT_SLUG
from rsched.messages.api_audit import _routine_dir, answered_decisions, queued_messages
from rsched.readmodels.items import item_counts, item_purpose, summaries
from rsched.readmodels.items import items as items_model
from rsched.runs import registry

router = APIRouter(tags=["items"])


def _report_header(routines_home: Path) -> dict | None:
    """The report's own meta, without the findings/decisions arrays — those are items now.

    FROM THE HOOK STREAM since F945 step 4 (`item_records.read_header`): this header sits beside
    rows the stream already answers for, and reading it off `audit/report.json` made one surface
    draw its two halves from two sources — a file a routine rewrites whole, possibly mid-run,
    against a stream that is append-only. Every observation stamps the provenance it saw, so the
    newest one IS the header, and no reading of this engine opens that file any more.
    """
    return item_records.read_header(routines_home)


@router.get("/items/orphans")
def orphans(request: Request) -> list[dict]:
    """The four ways work leaves the ledger without becoming an open item anywhere
    (readmodels/items/orphans.py, readmodels/items/prose_closures.py). All are invisible to every
    filter on the Messages page, so the page banners them above the list; all are surfaced rather
    than gated — a human judges.

    `kind: "deferral"` — an item deferred part of its scope into another, the carrier shipped
    its own scope and closed, and the deferred piece became an open item nowhere.
    `kind: "undelivered"` — an ADDRESSED report whose message never reached its target's inbox,
    so the target can never drain it and it sits open forever (D114).
    `kind: "prose-closure"` — a LIVE row a SETTLED report's prose claimed to dispose of while
    its fields named nothing (F793). The F770 check says so once, on the filing observation, to
    the one party who already believes the row is closed; this is its second reader, so a row
    stranded by a prose-only closure is visible to someone after that turn has passed.
    `kind: "unrecorded-order"` — a docs/designs.md entry (a decided order) that no finding or
    decision row quotes, so no count or filter can see the work (readmodels/items/design_orders.py).

    The banner is judged against the SAME fleet fact as the `unroutable` count on this page
    (`_fleet`, i.e. `registry.scan`'s keys): one predicate, so the two cannot say opposite
    things about one row (F768).
    """
    from rsched.readmodels.items import design_orders, prose_closures
    from rsched.readmodels.items import orphans as orphans_model

    server = request.app.state.server
    home = server.routines_home
    _, installed = _fleet(request)
    ledger = (items_model.build(_routine_dir(request), home)["items"]
              if _routine_dir(request).is_dir() else [])
    return (orphans_model.load(_routine_dir(request))
            + orphans_model.load_undelivered(home, installed)
            + list(prose_closures.load(home))
            + design_orders.unrecorded(server.source_repo, ledger))


@router.post("/items/orphans/{report_id}/discard")
def discard_orphan(request: Request, report_id: str) -> dict:
    """Discard an "addressed, never delivered" orphan (readmodels/orphans.find_undelivered): a
    row with a target but no inbox message, which no run can ever drain. Appends a `retracted`
    event so it reads `dropped` and leaves the banner + backlog. 404 unknown id, 409 when the
    row is not an undelivered orphan (delivered, already retracted, unaddressed, or its delivery
    is still waiting — that one is retracted from the routine's outbox instead).
    """
    from rsched.messages.reports.reports import discard_undelivered_report

    home = request.app.state.server.routines_home
    try:
        discard_undelivered_report(home, report_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"ok": True, "id": report_id}


@router.get("/items")
def items(request: Request,
          type_: Annotated[str, Query(alias="type")] = "",
          status: str = "", routine: str = "", target: str = "", owner: str = "",
          search: str = "", folded: bool = False, purpose: str = "",
          limit: int = 500) -> dict:
    """The merged item index, newest origin first. `counts` is always over the UNFILTERED
    set so the filter chips show what is there, not what is left after filtering.

    `routine` and `target` are the two ends of a report: who FILED it vs who it was addressed
    TO. A routine reconciling its own inbox wants the second, which had no filter before
    0.326.0 — so it asked with `?target=` , got the silently-unfiltered store, and the 1 MB
    body truncated into invalid JSON on the way back (R1404).

    A row another report has TAKEN OVER is left out of every list unless `folded=1` or a
    `search` names it: it is not a peer item (it cannot be answered and it settles with its
    carrier, whose card lists it), and counting it would put this page 14 apart from
    self-audit's own vitals line over the same ledger. Hidden from BROWSING, never from
    LOOKING SOMETHING UP.

    `owner` filters to who must act next (`item_counts.owner_of`) — the parts `counts.active`
    splits the worklist into, so a chip and its filter always agree.

    `purpose` is the other axis the operator asked for: `issue` for what a routine
    RAISED about this instance, `exchange` for a move in a thread between routines — a reply, a
    many-rows settlement, a closure. Measured when it was built, 1,716 of 3,837 report rows were
    exchanges, all under one `reports` chip. A run summary has no purpose and matches neither.
    """
    server = request.app.state.server
    routine_dir = _routine_dir(request)
    exists = routine_dir.is_dir()
    # A run's finish summary is an item too, and it comes from `registry.scan` rather than from
    # the maintenance record — so it is merged in BEFORE filtering, and it is served on the
    # `exists: False` branch as well: an instance without self-audit has no findings, but its
    # routines still have things to tell you.
    summary_rows = summaries.build(server)
    # What each row is FOR, stamped before anything filters or counts (`item_purpose.annotate`
    # says why it happens here and not in the memoized merge). A summary's purpose is empty by
    # design, and the key still has to exist: a filter reading an absent key and a count reading
    # one must not disagree about the same row.
    item_purpose.annotate(summary_rows)
    if not exists:
        only = items_model.filter_items(summary_rows, type_=type_, status=status,
                                        routine=routine, target=target, owner=owner,
                                        search=search, folded=folded, purpose=purpose)
        # No maintenance record, so nothing to stamp (F753): a summary's own origin IS its run
        # and is never rewritten, so it reads exactly, and the store stays unwritten here.
        page = only[:max(1, limit)]
        firstseen.annotate(page, firstseen.read_first_seen(server.routines_home))
        return {"exists": False, "routine": SELF_AUDIT_SLUG,
                "items": page, "total": len(only),
                "counts": item_counts.counts(summary_rows), "report": None, "last_run": None,
                "queued": [], "answered_decisions": []}

    merged = items_model.build(routine_dir, server.routines_home)
    all_items = summary_rows + merged["items"]
    # The merge's rows are the memo's own deep copies (`memo.memoized`, share=False), which is
    # what lets this stamp them in place — the same ground `firstseen.annotate` stands on.
    item_purpose.annotate(merged["items"])
    shown = items_model.filter_items(all_items, type_=type_, status=status,
                                     routine=routine, target=target, owner=owner,
                                     search=search, folded=folded, purpose=purpose)
    report = _report_header(server.routines_home)
    runs = registry.run_index(routine_dir, SELF_AUDIT_SLUG)
    last_run = None
    if runs:
        r = runs[0]
        last_run = {"run_id": r.run_id, "ts": r.ts, "state": r.state, "summary": r.summary[:400]}
    # The changelog as a whole rides along: an item's own history is on its card, but rows
    # that name no item would otherwise be unreachable once the Audit page is gone.
    changelog_path = routine_dir / "audit" / "changelog.jsonl"
    changelog = memo.memoized_shared(
        f"changelog:{changelog_path}", [changelog_path],
        lambda: items_model.read_changelog(changelog_path))
    readers, installed = _fleet(request)
    # The ORIGIN STAMP (F753, firstseen.py). This handler is the one place that holds the whole
    # merged id set, so it is the store's only writer: `stamp` adds an id it has never seen and
    # never moves one it has. The stamps ride on the rows being served rather than on the
    # memoized index — the set is only known after the merge, so a stamp written during a
    # request could not appear in that request's cached value, and a brand-new item would be
    # served undated on exactly the day it was born.
    store = firstseen.stamp(server.routines_home, (i["id"] for i in all_items))
    page = shown[:max(1, limit)]
    firstseen.annotate(page, store)
    return {"exists": True, "routine": SELF_AUDIT_SLUG,
            "items": page, "total": len(shown),
            # recomputed over the MERGED set: `counts` is documented as always being over the
            # unfiltered whole, so it has to include the summaries the page can now filter to.
            # `readers` are the routines that will run: only a report addressed to one of them
            # is IN TRANSIT rather than stuck. `installed` is every routine the home holds, so
            # a report addressed to a DELETED one is counted apart as unroutable instead of
            # sitting on a worklist nobody can drain (F738).
            "counts": item_counts.counts(all_items, readers=readers, installed=installed),
            "changelog": _light_changelog(list(reversed(changelog))[:60]),
            "report": report, "last_run": last_run,
            "queued": queued_messages(routine_dir),
            "answered_decisions": answered_decisions(routine_dir, report)}


#: What the page renders of a changelog row's summary: `summaryLine` in static/md.js takes the
#: FIRST non-blank line and nothing else. Everything after it was shipped and dropped.
CHANGELOG_SUMMARY_CHARS = 400


def _light_changelog(rows: list[dict]) -> list[dict]:
    """The changelog as the page uses it (F560).

    A release summary is 8-20 lines of markdown, and 60 of them carried 85,931 of this
    answer's 95,641 changelog bytes — measured on the live instance 2026-10-19. The
    page's changelog section renders `summaryLine(c.summary)`, the first line; an item's OWN
    history is already on its card, built server-side from the same file (`addressed`), with
    the full prose. So the whole-archive section carries the line it shows.

    Clipped rather than dropped: the section exists because rows that name no item would
    otherwise be unreachable once the Audit page is gone, and a reader looking one up needs
    the row, not its every word. The marker says the prose continues, so nobody reads a
    truncation as the whole entry.
    """
    light: list[dict] = []
    for row in rows:
        summary = str(row.get("summary") or "")
        head = next((line for line in summary.splitlines() if line.strip()), "")
        if len(head) > CHANGELOG_SUMMARY_CHARS:
            head = head[:CHANGELOG_SUMMARY_CHARS].rstrip() + "…"
        elif len(summary) > len(head):
            head = head + " …"
        light.append({**row, "summary": head})
    return light


def _fleet(request: Request) -> tuple[set[str], set[str]]:
    """`(readers, installed)` — the two fleet facts the counts need, off ONE home walk.

    `readers` are the routines the daemon may start a run of: a delivery will reach them, so a
    report addressed to one is in transit rather than stuck. `installed` is every routine the
    home holds whatever its state — a target outside it is addressed to nothing at all, and
    `registry.scan` is the authority for both because it is what the daemon itself reads
    (`.archive/` is skipped: an archived incarnation starts no run and owns no inbox).
    """
    scanned = registry.scan(request.app.state.server)
    return {slug for slug, info in scanned.items() if info.fireable}, set(scanned)


class ReadBody(BaseModel):
    # extra="forbid" like every other save path in this layer: `{"reed": false}` used to
    # mark the summary READ off the default, which is the silent-ignore R102 forbids.
    model_config = ConfigDict(extra="forbid")
    read: bool = True


@router.post("/items/{item_id}/read")
def set_item_read(request: Request, item_id: str, body: ReadBody) -> dict:
    """Dismiss (or un-dismiss) a routine's latest finish message (`{"read": true|false}`).

    Summaries only — the maintenance items have their own status vocabulary and are settled by
    the work, not by being looked at. The store is a WATERMARK per routine, so a newer run
    resurfaces on its own.
    """
    server = request.app.state.server
    if ":" not in item_id:
        raise HTTPException(400, "only a summary can be marked read — its id is a run id")
    read = body.read
    slug = summaries.mark_read(server.routines_home, item_id, read=read)
    return {"ok": True, "id": item_id, "routine": slug, "read": read}


@router.post("/items/read-all")
def mark_all_summaries_read(request: Request) -> dict:
    """Dismiss every currently-shown summary at once (F303 — without it, clearing the backlog
    is one click per routine).
    """
    server = request.app.state.server
    return {"ok": True, "marked": summaries.mark_all_read(server.routines_home, server)}

