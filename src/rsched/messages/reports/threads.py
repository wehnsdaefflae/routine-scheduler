"""Threads on the report ledger: which rows are still open, who owns a row, which rows a report
may dispose of or fold into itself, and how many threads one sender has open to one owner.

Every question takes the FOLDED rows (`ledger.read_reports`) rather than a path: the write path
asks them under the ledger lock about rows it already holds, and a write precondition must never
depend on a read model. "Open" is read one way throughout (`_is_open`).
"""

from __future__ import annotations

from rsched.items.records import SELF_AUDIT_SLUG

#: Who reads the UNADDRESSED stream, and therefore who an unaddressed row was given to.
TRIAGE_READER = SELF_AUDIT_SLUG

#: How many reports one routine may keep OPEN to one owner before the next is refused. Low on
#: purpose: the rule is about the reflex to open a parallel thread. A reply, a settlement and a
#: consolidation are never capped — each REDUCES the count.
OPEN_THREAD_CAP = 3


class ThreadCapError(Exception):
    """`routine` already has `open_ids` open to `target` — this would be one thread too many.

    Carries the ids so the refusal can put them in front of the run: one that only says "too
    many" leaves it nothing to fold into.
    """

    def __init__(self, routine: str, target: str, open_ids: list[str]) -> None:
        super().__init__(f"{routine} already has {len(open_ids)} reports open to {target}: "
                         f"{', '.join(open_ids)}")
        self.routine, self.target, self.open_ids = routine, target, open_ids


def _key(report_id: object) -> str:
    """A report id as every lookup here spells it."""
    return str(report_id or "").strip().upper()


def _by_id(rows: list[dict]) -> dict[str, dict]:
    return {_key(r.get("id")): r for r in rows}


def _disposals(row: dict) -> list[str]:
    """The ids one report disposes of: the exchange it `answers`, then every row it `settles`."""
    return [key for raw in (row.get("answers"), *(row.get("settles") or []))
            if (key := _key(raw))]


def _disposed(rows: list[dict]) -> set[str]:
    """Every id some report has disposed of. A RETRACTED reply disposes of nothing — its answer
    never arrived.
    """
    return {key for r in rows if not r.get("retracted") for key in _disposals(r)}


def _is_open(row: dict, disposed: set[str]) -> bool:
    """Does the owner still have this row? Not retracted, not folded into another thread, not
    itself a closure, and not disposed of by any report.
    """
    return not (row.get("retracted") or row.get("superseded") or row.get("closes")
                or _key(row.get("id")) in disposed)


def open_threads(rows: list[dict], *, routine: str, target: str) -> list[str]:
    """The report ids `routine` still has open to `target`, OLDEST FIRST (the ledger's own
    order), so the caller can name the one to fold into.
    """
    disposed = _disposed(rows)
    return [str(r.get("id"))
            for r in rows
            if r.get("routine") == routine and r.get("target") == target
            and _is_open(r, disposed)]


def still_owed(rows: list[dict], ids: list[str]) -> list[str]:
    """Which of `ids` nobody has disposed of yet, in the caller's order.

    A run's own list of what it owes learns only of the replies it files itself; a thread closed
    any other way (another routine, the operator, a fold) is no longer owed.
    """
    disposed = _disposed(rows)
    by_id = _by_id(rows)
    return [str(raw) for raw in ids
            if (row := by_id.get(_key(raw))) is not None and _is_open(row, disposed)]


def _chain(by_id: dict[str, dict], rid: str) -> list[str]:
    """`rid`, then every carrier it was folded into, to the END of the chain — LIVE row last.

    A carrier can itself be taken over later, so one hop is not the answer. The last id may be
    one the ledger does not have; a cycle ends the walk.
    """
    walked: list[str] = []
    at = _key(rid)
    while at and at not in walked:
        walked.append(at)
        fold = by_id.get(at, {}).get("superseded")
        at = _key((fold if isinstance(fold, dict) else {}).get("by"))
    return walked


def owner_of(rows: list[dict], rid: str) -> str | None:
    """Whose row is this — the routine it was DELIVERED to — or `""` when nobody owns it yet.
    `None` means the ledger does not have the id at all.

    A FOLDED row's owner is its carrier's target, following the chain to its end, so handing
    rows to their owner and then answering as that owner does not refuse itself.
    """
    by_id = _by_id(rows)
    chain = _chain(by_id, rid)
    if not chain or chain[0] not in by_id:
        return None
    for at in chain:
        if target := str(by_id.get(at, {}).get("target") or "").strip():
            return target
    # The chain ran out: the last stamp's own `to` is the owner that hop handed it to — and ""
    # where none can be read off (a carrier the ledger lacks, or a cycle).
    fold = by_id.get(chain[-1], {}).get("superseded")
    fold = fold if isinstance(fold, dict) else {}
    return "" if str(fold.get("by") or "").strip() else str(fold.get("to") or "").strip()


def disposable(rows: list[dict], ids: list[str], *,
               replier: str) -> tuple[list[str], list[str], list[str]]:
    """Split `ids` into those `replier` may dispose of, those delivered to SOMEONE ELSE, and
    those nobody has been given yet — the caller's order, each id named once.

    `answers` and `settles` dispose of a row for the routine it was delivered to, and for nobody
    else: otherwise a row leaves the ledger on any report's word, its own sender's included. The
    two refusals need different moves, so they stay apart: a row delivered elsewhere is its
    owner's to answer, an UNROUTED row has to be routed first. An id the ledger does not have is
    unrouted too. An unaddressed row's recipient is triage, so `TRIAGE_READER` may dispose of it.

    A WRITE precondition only: rows already disposed of otherwise stay settled.
    """
    allowed: list[str] = []
    elsewhere: list[str] = []
    unrouted: list[str] = []
    for raw in ids:
        rid = _key(raw)
        if not rid or rid in allowed or rid in elsewhere or rid in unrouted:
            continue
        owner = owner_of(rows, rid)
        if owner == "" and replier == TRIAGE_READER:
            owner = TRIAGE_READER
        if owner and owner == replier:
            allowed.append(rid)
        elif owner:
            elsewhere.append(rid)
        else:
            unrouted.append(rid)
    return allowed, elsewhere, unrouted


def disposed_by_non_owner(rows: list[dict]) -> list[dict]:
    """Every row some OTHER routine's report disposed of — in ledger order, one record each:
    `{id, ts, sender, title, owner, disposer, disposed_by}`.

    `disposable`'s verdict read over the rows already in the ledger, one call per disposer, so
    this listing cannot disagree with the refusal a run would get today. It re-opens nothing.
    The FIRST disposal of a row decides; `owner` is `""` for a row that went with nobody owning
    it.
    """
    first: dict[str, str] = {}                  # row id → the report id that disposed of it
    for row in rows:
        if row.get("retracted"):
            continue
        for claimed in _disposals(row):
            first.setdefault(claimed, _key(row.get("id")))
    by_id = _by_id(rows)
    per_disposer: dict[str, list[str]] = {}
    for claimed, by in first.items():
        per_disposer.setdefault(str(by_id.get(by, {}).get("routine") or ""), []).append(claimed)
    wrong: set[str] = set()
    for disposer, ids in per_disposer.items():
        _allowed, elsewhere, unrouted = disposable(rows, ids, replier=disposer)
        # An id the ledger does not have reads `unrouted` to the write gate; here it would
        # invent a victim.
        wrong |= {i for i in (*elsewhere, *unrouted) if i in by_id}
    return [{"id": rid, "ts": str(row.get("ts") or ""),
             "sender": str(row.get("routine") or ""),
             "title": str(row.get("title") or ""),
             "owner": owner_of(rows, rid) or "",
             "disposer": str(by_id.get(first[rid], {}).get("routine") or ""),
             "disposed_by": first[rid]}
            for row in rows
            if (rid := _key(row.get("id"))) in wrong]


def supersedable(rows: list[dict], ids: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """Split `ids` into those a new report may take over and those it may not — the caller's
    order, each id once, every refused one carrying WHY in the words its refusal prints.

    Three causes need three different moves, so they are never merged: unknown to the ledger,
    already RETRACTED, already FOLDED into another thread — whose clause names the live row of
    that thread, costing the caller no second turn.
    """
    by_id = _by_id(rows)
    ok: list[str] = []
    bad: dict[str, str] = {}
    for raw in ids:
        rid = _key(raw)
        if rid in ok or rid in bad:
            continue
        row = by_id.get(rid)
        if row is None:
            bad[rid] = "is unknown to the ledger"
        elif row.get("retracted"):
            bad[rid] = "was retracted"
        elif row.get("superseded"):
            bad[rid] = f"is folded into {_chain(by_id, rid)[-1]} — the live row; name that instead"
        else:
            ok.append(rid)
    return ok, list(bad.items())
