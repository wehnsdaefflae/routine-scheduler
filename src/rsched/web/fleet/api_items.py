"""The Messages page's item index: every finding, decision, report and finish summary with its
status, purpose, origin and the changelog rows that addressed it (docs/items.md), beside the
self-audit report's header; the ways work leaves that index; and the summaries' read markers.

`GET /items` is the one place holding the whole merged id set, so serving it is also what
records when each item was first seen (`items/firstseen.py`). Feedback on an item is
`api_audit`'s write, free-form text `routines/messages`'s.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from rsched.core import memo
from rsched.items import firstseen
from rsched.items.records import SELF_AUDIT_SLUG, read_header
from rsched.messages.audit_feedback import answered_decisions, queued_messages
from rsched.messages.reports.ledger import discard_undelivered_report
from rsched.readmodels.items import changelog, facets, index, lost_work, summaries
from rsched.runs import registry

from .api_audit import audit_dir

router = APIRouter(tags=["items"])

#: How many changelog rows ride along, newest first.
CHANGELOG_ROWS = 60
#: The longest line a changelog row's summary is clipped to.
CHANGELOG_SUMMARY_CHARS = 400
#: How much of the last self-audit run's summary the page's header carries.
LAST_RUN_SUMMARY_CHARS = 400


def _fleet(request: Request) -> tuple[set[str], set[str]]:
    """`(readers, installed)`, off ONE home walk: the routines the daemon may start a run of,
    so a report addressed to one is in transit rather than stuck; and every routine the home
    holds, so a report addressed outside it is addressed to nothing at all.
    """
    scanned = registry.scan(request.app.state.server)
    return {slug for slug, info in scanned.items() if info.fireable}, set(scanned)


def changelog_headlines(rows: list[dict]) -> list[dict]:
    """Copies of changelog rows with each `summary` cut to its first non-blank line, which is
    all the page renders of one; an item's own history carries the full prose on its card. A
    cut ends in `…`, so nobody reads the line as the whole entry.
    """
    headlines: list[dict] = []
    for row in rows:
        summary = str(row.get("summary") or "")
        head = next((line for line in summary.splitlines() if line.strip()), "")
        if len(head) > CHANGELOG_SUMMARY_CHARS:
            head = head[:CHANGELOG_SUMMARY_CHARS].rstrip() + "…"
        elif summary.strip() != head.strip():
            head += " …"
        headlines.append({**row, "summary": head})
    return headlines


def _last_run(routine_dir: Path) -> dict | None:
    """Self-audit's newest run as the page's header shows it, or None before its first."""
    run = registry.newest_run(routine_dir, SELF_AUDIT_SLUG)
    if run is None:
        return None
    return {"run_id": run.run_id, "ts": run.ts, "state": run.state,
            "summary": run.summary[:LAST_RUN_SUMMARY_CHARS]}


def _audit_side(routine_dir: Path, routines_home: Path) -> dict:
    """What the payload says about self-audit itself, beside the items: its report's header,
    its last run, its queued messages, the decisions answered since that report, and the
    changelog — whose rows that name no item would otherwise be unreachable.
    """
    path = routine_dir / "audit" / "changelog.jsonl"
    rows = memo.memoized_shared(f"changelog:{path}", [path], lambda: changelog.read(path))
    report = read_header(routines_home)
    return {"report": report, "last_run": _last_run(routine_dir),
            "queued": queued_messages(routine_dir),
            "answered_decisions": answered_decisions(routine_dir, report),
            "changelog": changelog_headlines(list(reversed(rows))[:CHANGELOG_ROWS])}


@router.get("/items")
def items(request: Request,
          type_: Annotated[str, Query(alias="type")] = "",
          status: str = "", routine: str = "", target: str = "", owner: str = "",
          search: str = "", folded: bool = False, purpose: str = "",
          limit: int = 500) -> dict:
    """The finish summaries, newest first, then the maintenance items, newest origin first,
    under the filters `facets.filter_items` defines. `total` counts the rows that match and
    `counts` the UNFILTERED set, so a filter chip shows what is there, not what is left after
    filtering.

    `exists` is false on an instance without self-audit: it has no maintenance record, and its
    routines' finish summaries are served all the same.
    """
    server = request.app.state.server
    home = server.routines_home
    routine_dir = audit_dir(request)
    exists = routine_dir.is_dir()
    rows = summaries.build(server) + (index.build(routine_dir, home)["items"] if exists else [])
    # Stamped before anything filters or counts, and in place: the rows are this request's own
    # copies. A summary's purpose is empty, and the key still has to exist.
    facets.stamp_purpose(rows)
    shown = facets.filter_items(rows, type_=type_, status=status, routine=routine,
                                target=target, owner=owner, search=search, folded=folded,
                                purpose=purpose)
    page = shown[:max(1, limit)]
    # Onto the served rows, never into the memoized index: an item first seen by this request
    # would be missing from the value that request reads. Summaries are no items, so without a
    # maintenance record nothing is written.
    firstseen.annotate(page, firstseen.stamp(home, (row["id"] for row in rows)))
    readers, installed = _fleet(request)
    audit_side = (_audit_side(routine_dir, home) if exists else
                  {"report": None, "last_run": None, "queued": [], "answered_decisions": []})
    return {"exists": exists, "routine": SELF_AUDIT_SLUG, "items": page, "total": len(shown),
            "counts": facets.counts(rows, readers=readers, installed=installed), **audit_side}


@router.get("/items/orphans")
def orphans(request: Request) -> list[dict]:
    """The ways work leaves the ledger without becoming an open item anywhere, which no filter
    on the page can show (`readmodels/items/lost_work.py`). Surfaced, never gated: a human
    judges. Each row's `kind` is one of:

    - `deferral` — an item handed part of its scope to a carrier that closed without it;
    - `undelivered` — an ADDRESSED report whose message never reached its target's inbox;
    - `prose-closure` — a live row a settled report's prose claimed to dispose of while its
      fields named nothing;
    - `unrecorded-order` — a docs/designs.md entry no finding or decision row quotes.
    """
    server = request.app.state.server
    home = server.routines_home
    routine_dir = audit_dir(request)
    # the same fleet fact `counts.active.unroutable` is judged by, so the two cannot disagree
    _, installed = _fleet(request)
    ledger = index.build(routine_dir, home)["items"] if routine_dir.is_dir() else []
    return (lost_work.load_deferrals(routine_dir)
            + lost_work.load_undelivered(home, installed)
            + list(lost_work.load_prose_closures(home))
            + lost_work.unrecorded_orders(server.source_repo, ledger))


@router.post("/items/orphans/{report_id}/discard")
def discard_orphan(request: Request, report_id: str) -> dict:
    """Retract an `undelivered` orphan, so it reads `dropped` and leaves the banner and the
    backlog. 404 for an unknown id, 409 for a row that is not one — a delivery still waiting
    is retracted from the routine's outbox instead.
    """
    try:
        discard_undelivered_report(request.app.state.server.routines_home, report_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"ok": True, "id": report_id}


class ReadBody(BaseModel):
    """Whether the summary is dismissed. A misspelt key is refused: dropped, it would mark the
    summary read off the default.
    """

    model_config = ConfigDict(extra="forbid")
    read: bool = True


@router.post("/items/{item_id}/read")
def set_item_read(request: Request, item_id: str, body: ReadBody) -> dict:
    """Dismiss (or un-dismiss) a routine's latest finish summary. Summaries only: a maintenance
    item is settled by the work, not by being looked at.
    """
    if ":" not in item_id:
        raise HTTPException(400, "only a summary can be marked read — its id is a run id")
    slug = summaries.mark_read(request.app.state.server.routines_home, item_id, read=body.read)
    return {"ok": True, "id": item_id, "routine": slug, "read": body.read}


@router.post("/items/read-all")
def mark_all_summaries_read(request: Request) -> dict:
    """Dismiss every currently-shown summary at once."""
    return {"ok": True, "marked": summaries.mark_all_read(request.app.state.server)}
