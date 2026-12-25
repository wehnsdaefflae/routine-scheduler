"""Work that is known and that nothing would bring back by itself: obligations a routine keeps
leaving open, ones whose next move is the operator's, and reports nobody owns.

An obligation says whom it waits on, and each is somebody's: the routine's own (`overdue`), the
operator's (`waiting_on_operator`), or parked with the world or another routine that runs.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from rsched.config import load_routine
from rsched.core.paths import read_json
from rsched.engine.finish import accounting
from rsched.engine.goals import obligations
from rsched.items.records import LIVE
from rsched.runs import finishline

from .items import index

#: How long a report may wait without an owner before it becomes the operator's decision.
UNOWNED_DAYS = 7
#: How long an obligation may wait on the WORLD (a release, a reply, a date) before it reads as
#: overdue again: long enough for a real wait, short enough that "external" is no hiding place.
EXTERNAL_DAYS = 30
#: How long "still wanted" on an obligation's card holds the next card off.
KEPT_DAYS = 7

#: The Decisions-card kinds: a report nobody owns, and an obligation that waits on the operator.
UNOWNED_KIND = "unowned-report"
OWED_KIND = "owed-obligation"

#: `{card key: date}` — when the operator last said "still wanted", under the routines home
#: (written by web/pending/api_owed_obligation.py).
KEPT_FILE = Path(".control") / "obligations-kept.json"

#: The routines a homeless report is usually someone's — offered after the routine that filed it.
_LIKELY = ("scheduler-builder", "self-audit", "routine-improver")


def starts_runs(home: Path, slug: str) -> bool:
    """Does `slug` name a routine that starts runs — present, switched on, not retired?"""
    d = home / slug
    cfg, _ = load_routine(d) if (d / "routine.yaml").is_file() else (None, [])
    return bool(cfg is not None and cfg.enabled and not finishline.goal_reached(d))


def card_key(ob: dict) -> str:
    """One obligation's identity across runs: routine, goal id, and the run that took it on —
    goal ids are per-run counters, so the id alone can name two different asks.
    """
    return f"{ob.get('routine')}/{ob.get('id')}/{ob.get('from_run')}"


def overdue(home: Path, today: date) -> dict[str, list[dict]]:
    """`{routine: [obligation + days, …]}` — each open past `obligations.OVERDUE_DAYS` whose next
    move is the routine's OWN.
    """
    out: dict[str, list[dict]] = {}
    for slug, ob in _obligations(home):
        days = _days_since(ob.get("since"), today)
        if days is None or days <= obligations.OVERDUE_DAYS or _parked(home, ob, today):
            continue
        out.setdefault(slug, []).append({**ob, "days": days})
    return out


def waiting_on_operator(home: Path, today: date) -> list[dict]:
    """Every open obligation, however young, that waits on the operator — with its `routine` and
    the `days` it has been open — except one he said within KEPT_DAYS is still wanted.
    """
    kept = read_json(home / KEPT_FILE)
    kept = kept if isinstance(kept, dict) else {}
    out = []
    for slug, ob in _obligations(home):
        row = {**ob, "routine": slug, "days": _days_since(ob.get("since"), today) or 0}
        kept_days = _days_since(kept.get(card_key(row)), today)
        if ob.get("waits") == accounting.OPERATOR and (kept_days is None
                                                       or kept_days >= KEPT_DAYS):
            out.append(row)
    return out


def unowned(home: Path, today: date) -> list[dict]:
    """Every live report older than UNOWNED_DAYS whose owner is nobody, or a routine that starts
    no run — as an `unowned-report` card's fields, `suggest` naming who might take it.
    """
    found = []
    for it in index.build(home / "self-audit", home)["items"]:
        if it["type"] != "report" or it["status"] not in LIVE:
            continue
        days = _days_since(it["origin"]["ts"], today)
        owner = str(it.get("to") or "")
        if days is None or days <= UNOWNED_DAYS or (owner and starts_runs(home, owner)):
            continue
        sender = str(it["origin"].get("routine") or "")
        suggest = [s for s in dict.fromkeys((sender, *_LIKELY)) if s and starts_runs(home, s)]
        found.append({"report": it["id"], "title": it["title"], "from": sender, "to": owner,
                      "days": days, "suggest": suggest})
    return found


def _obligations(home: Path) -> list[tuple[str, dict]]:
    """Every open obligation in the fleet, with the routine that holds it."""
    dirs = sorted(p for p in home.iterdir() if p.is_dir() and not p.name.startswith("."))
    return [(d.name, ob) for d in dirs for ob in obligations.load(d)]


def _parked(home: Path, ob: dict, today: date) -> bool:
    """Whether the next move is someone else's: the operator's, the world's for up to
    EXTERNAL_DAYS, or another routine's that runs — one that starts no run can never make it, so
    the obligation stays with its holder to re-route.
    """
    who = str(ob.get("waits") or "")
    if who == accounting.EXTERNAL:
        days = _days_since(ob.get("waits_since"), today)
        return days is None or days <= EXTERNAL_DAYS
    return bool(who) and (who == accounting.OPERATOR or starts_runs(home, who))


def _days_since(stamp: object, today: date) -> int | None:
    """Whole days from the calendar day `stamp` names, or None when it names none."""
    text = str(stamp)
    try:
        day = datetime.fromisoformat(text).date()
    except ValueError:
        try:
            day = date.fromisoformat(text[:10])
        except ValueError:
            return None
    return (today - day).days
