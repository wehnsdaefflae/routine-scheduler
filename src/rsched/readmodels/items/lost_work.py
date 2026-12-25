"""The four ways work leaves the ledger without becoming an open item anywhere, so no filter or
count of the Messages page can see it. Each row carries its `kind`:

- `deferral` — an item deferred part of its scope into a carrier that closed without it;
- `undelivered` — an addressed report whose message never reached its target's inbox;
- `prose-closure` — a live report a SETTLED report's prose claimed to dispose of;
- `unrecorded-order` — a docs/designs.md entry no finding or decision row quotes.

These read prose, so each SURFACES a row, quoted, for a human to judge, and gates nothing.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from pathlib import Path

from rsched.core import memo
from rsched.hooks.store import hooks_path
from rsched.items.records import read_report
from rsched.items.reports import REF_RE
from rsched.messages.reports import threads
from rsched.messages.reports.claims import opening_sentence, undisposed_claims
from rsched.messages.reports.ledger import read_reports, reports_path

from . import changelog
from .facets import is_installed
from .rows import moment

# ---- deferral ----------------------------------------------------------------------------

_CLOSED = ("addressed", "settled", "dropped")

#: The phrasings the ledger uses to defer work into another item, then that item's id. A new
#: phrasing is invisible to the check until it is added here.
_CARRIER = re.compile(
    r"(?:ships? with|rides?(?: on)?|deferred to|defer(?:red)? into|folded in(?:to)?|"
    r"carried into|moves? (?:in)?to|next increment[^.]{0,40}?)"
    r"[^.]{0,90}?\b([FDR]\d+)", re.IGNORECASE)


def deferrals(findings: list[dict], rows: list[dict]) -> list[dict]:
    """Every deferral whose carrier closed without delivering it, newest source first.
    `findings` is the current report's list; `rows` is the changelog in file order.

    A carrier delivered what its closure evidence NAMES: its own detail, or a changelog row
    whose `items` hold it. A row that merely mentions the carrier in prose is no evidence — the
    deferring sentence names both ids and would prove itself.
    """
    carriers = {str(f.get("id")): f for f in findings}
    evidence = {fid: [str(f.get("detail") or "")] for fid, f in carriers.items()}
    for row in rows:
        for fid in changelog.linked_ids(row):
            evidence.setdefault(fid, []).append(str(row.get("summary") or ""))

    sources = [(f"finding {f['id']}", {str(f["id"])}, str(f.get("detail") or ""), "")
               for f in findings if f.get("id")]
    sources += [(f"changelog {str(r.get('commit') or '')[:8]}", changelog.linked_ids(r),
                 str(r.get("summary") or ""), str(r.get("ts") or "")) for r in rows]

    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for label, source_ids, text, ts in sources:
        for m in _CARRIER.finditer(text):
            carrier = m.group(1)
            if carrier in source_ids or (label, carrier) in seen:
                continue
            status = str(carriers.get(carrier, {}).get("status") or "")
            if status not in _CLOSED:
                continue          # the open carrier still tracks what was deferred into it
            if any(source_ids & set(REF_RE.findall(said)) for said in evidence[carrier]):
                continue
            seen.add((label, carrier))
            out.append({
                "kind": "deferral", "source": label, "source_ids": sorted(source_ids),
                "carrier": carrier, "carrier_status": status, "ts": ts,
                "promise": text[max(0, m.start() - 90):m.end() + 80].strip(),
            })
    out.sort(key=lambda o: moment(o["ts"]), reverse=True)
    return out


def load_deferrals(routine_dir: Path) -> list[dict]:
    """`deferrals` over the current report's findings and self-audit's changelog. The findings
    come from the hook stream: `audit/report.json` may be half-rewritten by a live run.
    """
    findings = read_report(routine_dir.parent).get("findings") or []
    return deferrals(findings, changelog.read(routine_dir / "audit" / "changelog.jsonl"))


# ---- undelivered -------------------------------------------------------------------------


def undelivered(reports: list[dict], routines_home: Path,
                installed: Collection[str] = ()) -> list[dict]:
    """Every addressed report whose message is not in its target's inbox and never was read,
    newest first. `reports` is the folded ledger; `installed` is as `facets.is_installed` takes it.

    The check is the FILE: filing writes the row and the message in one call, so a missing
    message means no run can ever read it. A retracted or folded row lost its message on
    purpose, and a closure asks its target for nothing.
    """
    out: list[dict] = []
    for row in reports:
        target = str(row.get("target") or "")
        if not target or any(row.get(k) for k in ("delivered", "retracted", "superseded",
                                                  "closes")):
            continue
        item_id = str(row.get("id") or "")
        if (routines_home / target / "inbox" / f"msg-rep-{item_id}.json").exists():
            continue                      # waiting normally for the target's next run
        out.append({
            "kind": "undelivered", "id": item_id, "target": target,
            "target_installed": is_installed(target, installed),
            "from": str(row.get("routine") or ""), "ts": str(row.get("ts") or ""),
            "title": str(row.get("title") or ""),
        })
    out.sort(key=lambda o: moment(o["ts"]), reverse=True)
    return out


def load_undelivered(routines_home: Path, installed: Collection[str] = ()) -> list[dict]:
    """`undelivered` over the live report stream."""
    return undelivered(read_reports(reports_path(routines_home)), routines_home, installed)


# ---- prose-closure -----------------------------------------------------------------------


def _claims(row: dict) -> dict[str, str]:
    """Every id this row's prose claims to dispose of while its fields name it nowhere, mapped
    to the text that claimed it: the title, else the detail's opening sentence. Each text is
    judged alone, by the rule the filing observation warns with.
    """
    disposed = (str(row.get("answers") or ""),
                *(row.get("settles") or ()), *(row.get("supersedes") or ()))
    out: dict[str, str] = {}
    for text in (str(row.get("title") or ""), opening_sentence(str(row.get("detail") or ""))):
        for claimed in undisposed_claims(title=text, detail="", disposed=disposed):
            out.setdefault(claimed, text.strip())
    return out


def prose_closures(rows: list[dict]) -> list[dict]:
    """Every live row a settled report's prose claimed to dispose of, newest claim first.
    `rows` is the folded ledger.

    An OPEN claimant is not flagged: its thread is still being worked and its author can still
    add the field. Live means `threads.still_owed`, the ledger's own reading. `owner` is the
    only routine whose `settles` can end the row.
    """
    claims = [(row, str(row.get("id") or "").strip().upper(), claimed, words)
              for row in rows if not row.get("retracted")
              for claimed, words in _claims(row).items()]
    if not claims:
        return []
    owed = set(threads.still_owed(rows, [i for _, claimant, claimed, _ in claims
                                         for i in (claimant, claimed)]))
    by_id = {str(r.get("id") or "").strip().upper(): r for r in rows}
    out = [{
        "kind": "prose-closure", "id": claimed,
        "title": str(by_id[claimed].get("title") or ""),
        "ts": str(by_id[claimed].get("ts") or ""),
        "owner": threads.owner_of(rows, claimed) or "",
        "claimed_by": claimant, "claimed_by_routine": str(row.get("routine") or ""),
        "claimed_ts": str(row.get("ts") or ""), "claim": words,
    } for row, claimant, claimed, words in claims if claimed in owed and claimant not in owed]
    out.sort(key=lambda o: moment(o["claimed_ts"]), reverse=True)
    return out


def load_prose_closures(routines_home: Path) -> list[dict]:
    """`prose_closures` over the live report stream, memoized on the stream. The result is
    SHARED: treat it as immutable.
    """
    path = reports_path(routines_home)
    return memo.memoized_shared(f"prose-closures:{path}", [hooks_path(routines_home)],
                                lambda: prose_closures(read_reports(path)))


# ---- unrecorded-order --------------------------------------------------------------------

#: A heading's trailing parenthetical, "(decided …)" or "(<review ids>)". A row names the work,
#: so quoting the heading without it still records the order.
_TAIL = re.compile(r"\s*\([^()]*\)\s*$")


def designs_path(source_repo: Path) -> Path:
    """The file whose every `## ` entry is a decided, unbuilt order."""
    return source_repo / "docs" / "designs.md"


def unrecorded_orders(source_repo: Path, items: list[dict]) -> list[dict]:
    """`{kind, heading}` for each docs/designs.md entry no finding or decision in `items`
    quotes, in file order. An instance holding neither has nobody to record an order, so it
    reports none.
    """
    ledger = [i for i in items if i.get("type") in ("finding", "decision")]
    if not ledger:
        return []
    try:
        text = designs_path(source_repo).read_text(encoding="utf-8")
    except OSError:
        return []
    said = "\n".join(f"{i.get('title') or ''}\n{i.get('detail') or ''}" for i in ledger).lower()
    headings = [h.strip() for h in re.findall(r"^## (.+)$", text, flags=re.MULTILINE)]
    return [{"kind": "unrecorded-order", "heading": heading} for heading in headings
            if (core := _TAIL.sub("", heading).strip().lower()) and core not in said]
