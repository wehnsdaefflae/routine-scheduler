"""The axes the Messages page filters and counts item rows by, over the maintenance index and
the finish summaries alike: status, type, OWNER (who must act next) and PURPOSE (what a row is
for). A chip's number and the filter it applies read one predicate, so they always agree.

Everything here is pure. Which routines exist and which will run is the CALLER's knowledge; a
caller that does not say gets no judgement about either.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection

from rsched.items.records import LIVE

from .rows import RECURRED

#: The statuses that are outstanding work: the live ones, and a closed item that came back.
OUTSTANDING = (*LIVE, RECURRED)

#: The owner of an UNADDRESSED report: self-audit's triage stream, where it waits to be routed.
TRIAGE = "triage"
#: The owner of a finding or decision whose row names none. Left visibly unknown, never
#: inferred from the row's status or prose.
UNASSIGNED = "unassigned"

#: Purpose: a row that raises something about the system.
ISSUE = "issue"
#: Purpose: a move in a thread between routines — the row exists because another one did.
EXCHANGE = "exchange"
#: The purpose of a run's finish summary, which is no maintenance item. It matches no query.
NO_PURPOSE = ""

#: The filing fields that make a report a move in an exchange. `supersedes` is not one: folding
#: rows makes this report their THREAD, which is still somebody's problem to solve.
_EXCHANGE_FIELDS = ("answers", "settles", "closes")


def owner_of(item: dict) -> str:
    """Who must act on a maintenance item next: the routine a report is addressed TO, or the
    `owner` self-audit wrote on a finding or decision (a routine slug, or `operator`).
    """
    if item["type"] == "report":
        return str(item.get("to") or "") or TRIAGE
    return str(item.get("owner") or "") or UNASSIGNED


def purpose_of(item: dict) -> str:
    """What the row is FOR, read off its filing fields and so fixed for its life: an answered
    issue is still an issue. Every finding and decision is one.
    """
    if item["type"] == "summary":
        return NO_PURPOSE
    if item["type"] == "report" and any(item.get(field) for field in _EXCHANGE_FIELDS):
        return EXCHANGE
    return ISSUE


def stamp_purpose(items: list[dict]) -> None:
    """Write `purpose` onto rows about to be served, in place."""
    for item in items:
        item["purpose"] = purpose_of(item)


def is_installed(target: str, installed: Collection[str]) -> bool:
    """Is `target` a routine this instance holds, whatever its state? `installed` is
    `registry.scan`'s keys, the daemon's own authority: a directory's name is not a routine's
    slug, and an archived routine is absent. Empty means the caller has not said what the fleet
    is, and nothing is judged gone.
    """
    return not installed or target in installed


def in_transit(item: dict, readers: Collection[str]) -> bool:
    """An addressed report still waiting for the next run of a target that WILL run (`readers`):
    nobody can act on it before. One aimed at a routine that starts no run is not in transit —
    it stays on the worklist, where it reads as the stuck row it is.
    """
    return (item["type"] == "report" and item["status"] == "open"
            and str(item.get("to") or "") in readers)


def unroutable(item: dict, installed: Collection[str]) -> bool:
    """An addressed report whose target is gone (`is_installed`): no run can ever drain it, so
    only a person can re-route or retract it.
    """
    target = str(item.get("to") or "")
    return item["type"] == "report" and bool(target) and not is_installed(target, installed)


def _active_part(item: dict, readers: Collection[str], installed: Collection[str]) -> str:
    """Which part of `counts`' `active` an outstanding row belongs to."""
    if item["type"] == "summary":
        return "unread"
    if item.get("superseded"):
        return "folded"
    if unroutable(item, installed):
        return "unroutable"
    return "in_transit" if in_transit(item, readers) else "worklist"


def counts(items: list[dict], readers: Collection[str] = (),
           installed: Collection[str] = ()) -> dict:
    """Totals by `type`, `status` and `purpose` over the UNFILTERED rows, and `active`: the
    outstanding rows split into parts that never overlap, because they leave the list in
    different ways and their sum answers no question.

    - `worklist` — items someone must act on now, with `by_owner` splitting it, largest first;
    - `unread` — summaries not yet read;
    - `folded` — rows another report took over, which settle with their carrier;
    - `unroutable` — reports addressed to a routine that no longer exists;
    - `in_transit` — reports waiting for their target's next run.
    """
    outstanding = [item for item in items if item["status"] in OUTSTANDING]
    parts = Counter(_active_part(item, readers, installed) for item in outstanding)
    by_owner = Counter(owner_of(item) for item in outstanding
                       if _active_part(item, readers, installed) == "worklist")
    return {"type": dict(Counter(item["type"] for item in items)),
            "status": dict(Counter(item["status"] for item in items)),
            "purpose": dict(Counter(p for item in items if (p := purpose_of(item)))),
            "active": {part: parts[part] for part in
                       ("worklist", "unread", "folded", "unroutable", "in_transit")}
            | {"by_owner": dict(sorted(by_owner.items(), key=lambda kv: (-kv[1], kv[0])))}}


def _mentions(item: dict, needle: str) -> bool:
    """`needle` in the item's id, prose or changelog summaries — the summaries because an
    archive-only item has no prose of its own.
    """
    hay = [item["id"], item["title"], item["detail"], *(a["summary"] for a in item["addressed"])]
    return needle in " ".join(str(h) for h in hay).lower()


def filter_items(items: list[dict], *, type_: str = "", status: str = "",
                 routine: str = "", target: str = "", owner: str = "", search: str = "",
                 folded: bool = False, purpose: str = "") -> list[dict]:
    """The rows matching every filter given; an empty one matches all.

    `status` is a comma list. `routine` is who FILED an item and `target` who a report was
    addressed TO. `owner` is `owner_of` and `purpose` is `purpose_of`; a summary has neither.
    `search` is a case-insensitive substring. A row another report took over is hidden from
    BROWSING, never from looking something up: `folded` or a `search` still reaches it.
    """
    needle = search.strip().lower()
    statuses = {s.strip() for s in status.split(",") if s.strip()}

    def matches(item: dict) -> bool:
        return ((folded or bool(needle) or not item.get("superseded"))
                and (not type_ or item["type"] == type_)
                and (not purpose or purpose_of(item) == purpose)
                and (not statuses or item["status"] in statuses)
                and (not routine or item["origin"]["routine"] == routine)
                and (not target or str(item.get("to") or "") == target)
                and (not owner or (item["type"] != "summary" and owner_of(item) == owner))
                and (not needle or _mentions(item, needle)))

    return [item for item in items if matches(item)]
