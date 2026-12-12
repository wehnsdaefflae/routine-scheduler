"""The Decisions rows' READER stamp — `pickup` on every answer a run has not consumed yet, and
`config_target_gone` on a proposal whose target the fleet no longer holds.

What the states mean, and why `never` is stated only when known, is `readmodels/answer_pickup`
(the one derivation; the daily owed-work sweep reads it too). This stamps it on the rows
`open_decisions` returns. The rows are COPIED: `open_decisions` is memoized, and a stamp written
into the memo would outlive the state it describes.
"""

from __future__ import annotations

from .. import lanes, registry
from ..readmodels.answer_pickup import pickup_of

#: A proposal's target is resolved and validated when the question is ASKED, so a card's
#: `config_target` is a routine that existed then — an invariant a later DELETION breaks, and
#: nothing re-checks it. The card keeps offering `approve & apply`, the PATCH 404s
#: (`web/routines_common`), and the operator meets a button that cannot work: one card was
#: clicked 17 times across ten hours, each click answered `no routine '<slug>'`. Addressed
#: reports have had the same fact under the name `unroutable` since F738 (`readmodels/
#: item_counts`); this is it for a config proposal, where the cost is not an uncountable row
#: but a control that lies.
TARGET_GONE = "config_target_gone"


def targets_gone(server, items: list[dict]) -> list[dict]:
    """`items` with `config_target_gone: True` on every row proposing a patch for a routine the
    home does not hold — the one fact the card needs to stop offering a button that 404s.

    Read off `registry.scan`, the same authority the Items page's `unroutable` uses, and only
    when some row names a target at all: the scan is memoized and single-flighted, but a read
    nothing needs is still a read. An UNANSWERED row is stamped too — the operator meets that
    button first, and a proposal he can neither apply nor dismiss is the worse half.
    """
    named = {str(q.get("config_target") or "") for q in items}
    named.discard("")
    if not named:
        return items
    installed = set(registry.scan(server))
    gone = named - installed
    if not gone:
        return items
    return [{**q, TARGET_GONE: True} if str(q.get("config_target") or "") in gone else q
            for q in items]


def annotate(state, items: list[dict]) -> list[dict]:
    """`items` with a `pickup` on every answered row a run has not consumed yet."""
    items = targets_gone(state.server, items)
    sched, runner = getattr(state, "scheduler", None), getattr(state, "runner", None)
    if sched is None or runner is None or not any(_in_flight(q) for q in items):
        return items
    server = state.server
    lane_of = lanes.scheduled_lane_by_member(server.routines_home)
    out = []
    for q in items:
        if not _in_flight(q):
            out.append(q)
            continue
        home = ("conversations" if q.get("conversation")
                else "background" if q.get("background") else "routines")
        pick = pickup_of(server, home, str(q.get("routine") or ""),
                         next_fires=sched.next_fires, lane_next_fires=sched.lane_next_fires,
                         is_active=runner.is_active, lane_of=lane_of)
        out.append({**q, "pickup": pick} if pick else q)
    return out


def _in_flight(q: dict) -> bool:
    return bool(q.get("answered")) and not q.get("settled")
