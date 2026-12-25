"""What one read of `GET /api/questions` carries, cut from the whole catalog.

Open rows, and answers no run has taken yet, are sent IN FULL: everything that counts what waits
reads exactly those. SETTLED rows are history, so they are a WINDOW: the newest a caller asks for
(none by default), projected to the fields a receipt card reads — plus, at any age, those whose
`config_patch` nobody has ruled on, because they still wait on the operator. A read that left
rows out says so.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from rsched.config import ServerConfig
from rsched.core import stamps
from rsched.messages import patchreceipt, withdraw
from rsched.readmodels.attention import attention_for_runs

from . import prospects
from .catalog import open_decisions, record_dir

#: The most settled rows one read may ask for: the catalog caps them per asker, and the number
#: of askers keeps growing.
SETTLED_MAX = 1000

#: What a settled receipt card reads (`static/views/decisions/page.js`'s answered branch, the
#: declined chip, the unapplied-patch bar), and nothing else: an ask's machinery means nothing once
#: it is answered. A field a settled surface needs is added here, or it never reaches the page.
SETTLED_FIELDS = frozenset({
    "qid", "routine", "conversation", "background", "owner", "meta", "mode", "type",
    "report", "report_target", "question", "asked", "run_id", "run_state",
    "answered", "answer", "answer_source", "settled", "ran_now", "consumed",
    "first_consumed", "revised", "decision", "reason", "settled_by",
    "config_patch", "config_target", "supersedes",
    # a withdrawn card has no answer: these are its whole receipt
    withdraw.WITHDRAWN, withdraw.RETRACTED, withdraw.SUPERSEDED_BY,
    # without the dismissal, a dismissed row would come back into the Unapplied band
    patchreceipt.APPLIED, patchreceipt.TARGET, patchreceipt.NOTE, patchreceipt.DISMISSED,
    # without these, an unruled row's card would offer an apply that can only fail
    prospects.TARGET_GONE, prospects.PATCH_UNFIT,
})

_NEVER = datetime.min.replace(tzinfo=UTC)


def _taken(row: dict) -> datetime:
    """When a run took the answer — the archive's `consumed`; an audit decision carries no
    such stamp, so its report's `asked` (the report that still lists it) stands in.
    """
    return stamps.instant(row.get("consumed")) or stamps.instant(row.get("asked")) or _NEVER


def window(items: list[dict], *, settled: int = 0, routine: str = "") -> dict:
    """`{"items": [...], "settled_total": N}` — the open rows whole, the newest `settled` of
    the settled ones projected, in that order; `routine` keeps one asker's rows alone.

    A window that leaves rows out carries a `settled_note` saying how to ask for them: a
    ROUTINE reads this API with no console in front of it, and a cut it is not told about reads
    exactly like "nothing was ever answered".
    """
    if routine:
        items = [q for q in items if q.get("routine") == routine]
    history = [q for q in items if q.get("settled")]
    history.sort(key=_taken, reverse=True)
    cut = max(0, min(settled, SETTLED_MAX))
    sent = history[:cut] + [q for q in history[cut:] if patchreceipt.unruled(q)]
    shown = [{k: v for k, v in q.items() if k in SETTLED_FIELDS} for q in sent]
    page: dict = {"items": [q for q in items if not q.get("settled")] + shown,
                  "settled_total": len(history)}
    if len(shown) < len(history):
        page["settled_note"] = (
            f"{len(history) - len(shown)} of {len(history)} settled decisions are not in "
            f"items — ask with ?settled=<n> (newest first, at most {SETTLED_MAX}) and "
            "?routine=<slug> for one routine's own")
    return page


def with_attention(server: ServerConfig, items: list[dict]) -> list[dict]:
    """Each unsettled row with its asking run's `attention` rows, the health stream read once for
    the whole page. A row whose run is unknown carries none.

    The attention row for this very ask is left out: the card IS that ask.
    """
    dirs = {str(q["qid"]): str(record_dir(server, q) / "runs" / _run_ts(q)) for q in items
            if q.get("qid") and q.get("run_id") and q.get("routine") and not q.get("settled")}
    if not dirs:
        return items
    folded = attention_for_runs(server.routines_home, sorted(set(dirs.values())))
    out = []
    for q in items:
        run_dir = dirs.get(str(q.get("qid") or ""))
        out.append(q if run_dir is None else
                   {**q, "attention": [r for r in folded.get(run_dir, [])
                                       if r.get("id") != q["qid"]]})
    return out


def _run_ts(q: dict) -> str:
    return str(q["run_id"]).rpartition(":")[2]


def open_window(state: Any, *, settled: int = 0, routine: str = "") -> dict:
    """The route's whole read: the catalog, each row's prospects and attention, the window.
    `state` is the web app's (`prospects.annotate`).
    """
    items = prospects.annotate(state, open_decisions(state.server))
    return window(with_attention(state.server, items), settled=settled, routine=routine)
