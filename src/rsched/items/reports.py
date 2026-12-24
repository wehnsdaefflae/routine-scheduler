"""A report (`R<n>`) as an item: its shape, and a status DERIVED from the report ledger.

A finding's or decision's status is read from where self-audit wrote it; a report has no such
author. Its status is folded from the event stamps the engine put on its ledger row —
delivered, retracted, superseded — and from the later reports that answered or took it over.
A superseded row reads the status of the THREAD it joined, and that thread can itself have been
folded into a later one, which is why carriers are resolved before rows are rendered. The
precedence rules are docs/items.md § Reports.
"""

from __future__ import annotations

import re

#: An item id named in CURRENT prose, report ids included. No digit ceiling: report ids are
#: minted without one, and a capped pattern matches nothing at all past its cap.
REF_RE = re.compile(r"\b([FDR]\d+)\b")


def refs(item_id: str, *parts: str) -> list[str]:
    """Other item ids named in this item's own prose, so the graph is navigable."""
    return sorted(set(REF_RE.findall(" ".join(parts))) - {item_id})


def event_stamp(row: dict, key: str) -> dict:
    """One folded EVENT stamp off a report row (`delivered`, `retracted`, `superseded`), or
    `{}`. Every site that asks whether a row was folded asks here: a hand-trimmed ledger can
    leave a non-dict there, and two sites reading it differently disagree about which rows
    are folded.
    """
    value = row.get(key)
    return value if isinstance(value, dict) else {}


def _status(row: dict, item_id: str, addressed: list[dict], closed_by: dict[str, str],
            carrier_status: dict[str, str]) -> str:
    """Where a report has got to, first match wins:

    - `dropped` — the user retracted it before its target consumed it;
    - the CARRIER's status — it was superseded, so the report it was folded into is its
      thread and it is no longer an open item of its own (`in_progress` for an unknown
      carrier: it was handed off, and what happened next is not visible);
    - `settled` — it carries `closes: true` (born settled, asking nothing back), or a later
      report disposed of it with `answers` or `settles`;
    - `addressed` — a changelog row names it;
    - `in_progress` — its target's run drained it;
    - `open`.
    """
    if event_stamp(row, "retracted"):
        return "dropped"
    if superseded := event_stamp(row, "superseded"):
        return carrier_status.get(str(superseded.get("by") or ""), "in_progress")
    if row.get("closes") or item_id in closed_by:
        return "settled"
    if addressed:
        return "addressed"
    return "in_progress" if event_stamp(row, "delivered") else "open"


def report_row_item(row: dict, addressed: list[dict], closed_by: dict[str, str],
                     carrier_status: dict[str, str]) -> dict:
    """One `R<n>` as an item row: what was raised, by whom, and how far it has got.

    `closed_by` maps a disposed report to the reply that did it (served as `answered_by`);
    `carrier_status` is `resolved_carriers`' answer. A folded row's `to` is its carrier's
    target: it WAS handed over, so it must not read as owned by nobody.
    """
    item_id = str(row.get("id") or "").strip().upper()
    title, detail = str(row.get("title") or ""), str(row.get("detail") or "")
    superseded = event_stamp(row, "superseded")
    return {
        "id": item_id, "type": "report",
        "status": _status(row, item_id, addressed, closed_by, carrier_status),
        "title": title, "detail": detail,
        "origin": {"routine": str(row.get("routine") or ""),
                   "run_id": str(row.get("run_id") or ""),
                   "ts": str(row.get("ts") or ""), "commit": ""},
        "addressed": addressed, "evidence": [],
        "refs": refs(item_id, title, detail, str(row.get("answers") or ""),
                     " ".join(str(i) for i in (row.get("settles") or []))),
        "archive_only": False,
        "to": str(row.get("target") or superseded.get("to") or ""),
        "delivered": event_stamp(row, "delivered"),
        "retracted": event_stamp(row, "retracted"),
        "superseded": superseded,
        "supersedes": [str(i) for i in (row.get("supersedes") or [])],
        "settles": [str(i) for i in (row.get("settles") or [])],
        "answers": str(row.get("answers") or ""),
        "closes": bool(row.get("closes")),
        "answered_by": closed_by.get(item_id, ""),
    }


def resolved_carriers(rows: list[dict], carrier_status: dict[str, str]) -> dict[str, str]:
    """Report id → the status of the THREAD it belongs to, following `superseded.by` to the
    end of the chain, so a row reads the thread that is live rather than an intermediate
    carrier that was itself folded.

    A cycle or a dangling `by` resolves to nothing and the caller's default applies: no write
    produces either, but a hand-trimmed ledger must not spin.
    """
    folds = {str(r.get("id") or "").upper(): str(stamp.get("by") or "")
             for r in rows if (stamp := event_stamp(r, "superseded"))}
    out: dict[str, str] = dict(carrier_status)
    for start, first in folds.items():
        seen, at = {start}, first
        while at and at not in carrier_status and at in folds and at not in seen:
            seen.add(at)
            at = folds[at]
        if at in carrier_status:
            out[start] = carrier_status[at]
    return out
