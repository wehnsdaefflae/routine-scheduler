"""The WIRE shape of `GET /api/questions` — what one read of the decisions list carries (F810).

`decisions_read.open_decisions` is the whole catalog: every open ask, every answer still in
flight, and the durable SETTLED archive (F525) of every routine and conversation, up to
`decisions_read.SETTLED_CAP` per dir. Served as is, that was ~1.1 MB on this instance on
2026-11-05 — 389 settled rows came to 1.08 MB, the 12 open asks and the open audit decisions to
the rest — and `static/app.js` refetches it every 30 s in every open tab, for a header badge that
counts only the OPEN ones. The archive is history, and history was being shipped to a counter.

So the route bounds what it sends, three ways, and memoizes nothing of its own (the catalog it
cuts is already memoized and single-flighted, `readmodels/memo`):

- OPEN rows, and answers still in flight (`answered` but not `settled` — the run has not taken
  them yet, and each carries its `pickup`: who reads it, when), are sent IN FULL, always.
  Everything that counts what waits reads exactly those.
- SETTLED rows (a run has consumed the answer) are a WINDOW: the `settled` newest across the
  whole instance, newest first by when a run took them, and NONE unless a caller asks — except
  a row whose `config_patch` nobody has ruled on (`patchreceipt.unruled`), which still waits on
  the operator and so is sent at any age, after the window.
  `settled_total` says how many exist, so the page that shows them says "newest k of N" and
  offers more instead of silently truncating — the Decisions page is the one console reader
  that asks (`static/questions-store.js` `wantSettled`).
- A settled row is PROJECTED to the fields its receipt card reads (`SETTLED_FIELDS`): options,
  defaults, batch ids and the access-request entity list are an ask's machinery and mean
  nothing once it is answered.

`routine` narrows every row to one routine's or conversation's own, for an API caller that
wants its own history (self-audit reads its answered questions at orient) rather than the
fleet's newest.
"""

from __future__ import annotations

from datetime import UTC, datetime

from rsched.core import stamps
from rsched.messages import patchreceipt, withdraw
from rsched.readmodels.attention import attention_for_runs

from . import decision_pickup
from .decisions_read import _record_dir, open_decisions

#: The most settled rows one read may ask for. The archive is capped per dir already
#: (`decisions_read.SETTLED_CAP`); this bounds one request against a fleet that keeps growing.
SETTLED_MAX = 1000

#: What a settled receipt card reads (static/views/questions.js's answered branch, the
#: declined chip, the unapplied-patch bar, the shared store's answered-here healing) — and
#: nothing else. A field a new settled surface needs is added here, deliberately.
SETTLED_FIELDS = frozenset({
    "qid", "routine", "conversation", "background", "owner", "meta", "mode", "type",
    "report", "report_target", "question", "asked", "run_id", "run_state",
    "answered", "answer", "answer_source", "settled", "ran_now", "consumed",
    "first_consumed", "revised", "decision", "reason", "settled_by",
    "config_patch", "config_target",
    "supersedes",   # the cards this one replaced — a settled replacement still names them
    # F943: a card the ASKING routine took back. The row carries no answer at all, so these
    # three are the whole receipt — that it was withdrawn, why, and (for a supersession) which
    # question is the live one now. Cut here, the history card would say a decision was
    # settled and nothing about what became of it.
    withdraw.WITHDRAWN, withdraw.RETRACTED, withdraw.SUPERSEDED_BY,
    patchreceipt.APPLIED, patchreceipt.TARGET, patchreceipt.NOTE,
    # The patch's THIRD disposition, added here deliberately because a new SETTLED surface
    # reads it: the Decisions page's unapplied band holds answered rows whose patch nobody has
    # ruled on, and a dismissal is what takes a row out of it. Projected away, a settled
    # dismissed row would come back over the wire looking unruled — so the band the operator
    # just cleared would reappear on the next read of the page, which reads as "didn't work".
    patchreceipt.DISMISSED,
    # Why a settled row's patch CANNOT be applied — its target is gone, or the apply would
    # refuse its body. An unruled row is sent at any age so the operator can rule on it; cut
    # here, its card would offer an apply that can only fail.
    decision_pickup.TARGET_GONE, decision_pickup.PATCH_UNFIT,
})

_NEVER = datetime.min.replace(tzinfo=UTC)


def _taken(row: dict) -> datetime:
    """When a run took the answer — the archive's `consumed`; an audit decision carries no
    such stamp, so its report's `asked` (the report that still lists it) stands in.
    """
    return stamps.instant(row.get("consumed")) or stamps.instant(row.get("asked")) or _NEVER


def window(items: list[dict], *, settled: int = 0, routine: str = "") -> dict:
    """`{"items": [...], "settled_total": N}` — the open rows whole, the newest `settled` of
    the settled ones projected, in that order. When the window leaves rows out, a
    `settled_note` says how to ask for them: a ROUTINE reads this API with no console in
    front of it (self-audit, config-optimizer), and a cut it is not told about reads exactly
    like "nothing was ever answered".
    """
    if routine:
        items = [q for q in items if q.get("routine") == routine]
    history = [q for q in items if q.get("settled")]
    history.sort(key=_taken, reverse=True)
    cut = max(0, min(settled, SETTLED_MAX))
    # A settled row whose patch nobody has ruled on still waits on the operator, so no window
    # cuts it: cut away, it left the Unapplied band and the badge with nothing ruled on it.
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


def with_attention(server, items: list[dict]) -> list[dict]:
    """Each OPEN row with its asking run's `attention` rows (D289), folded in one pass for the
    whole page (`readmodels/attention.attention_for_runs`) — the card's context leads with them.

    The row for this very ask is left out: the card IS that ask, so repeating it as context
    (or, for a blocking one, as its block) would say the same thing twice. A settled row, or
    one whose run is unknown, carries none.
    """
    dirs = {str(q["qid"]): _record_dir(server, q) / "runs" / str(q["run_id"]).rpartition(":")[2]
            for q in items if q.get("qid") and q.get("run_id") and q.get("routine")
            and not q.get("settled")}
    if not dirs:
        return items
    folded = attention_for_runs(server.routines_home, sorted({str(d) for d in dirs.values()}))
    out = []
    for q in items:
        run_dir = dirs.get(str(q.get("qid") or ""))
        rows = folded.get(str(run_dir), []) if run_dir is not None else []
        out.append({**q, "attention": [r for r in rows if r.get("id") != q["qid"]]}
                   if run_dir is not None else q)
    return out


def open_window(state, *, settled: int = 0, routine: str = "") -> dict:
    """The route's whole read: the catalog, every in-flight answer's READER stamped on it
    (`decision_pickup` — an answer nothing will read is the operator's again), each open row's
    asking-run attention rows, the window.
    """
    items = decision_pickup.annotate(state, open_decisions(state.server))
    return window(with_attention(state.server, items), settled=settled, routine=routine)
