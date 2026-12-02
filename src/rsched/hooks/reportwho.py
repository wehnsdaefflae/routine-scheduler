"""WHO a report hook concerns — the one reading a fold by recipient may use.

Step 1 of the "one stream, one page" campaign (F945), and a prerequisite rather than a feature:
the operator's answer is to let the hook stream subsume the Messages page, and every such fold
groups rows by WHOM they are about. Over the raw stream that fold is wrong, by construction.

A FILING row names its recipient in the addressee (`routine:<slug>`, else `triage`). A LIFECYCLE
row — `delivered`, `retracted`, `superseded` — carries `addressee: triage` whatever the report's
recipient is, because the ledger projection is required to be INVERTIBLE
(`reportproj.rows_for(reportinv.hook_of_row(row)) == row`, pinned per row shape) and the ledger's
event rows carry no target field: inventing one in the addressee would make the round trip emit a
key the ledger never had. So the recipient of a lifecycle fact lives in the payload (`to`) when
the event names it, and otherwise only in the FILING row for the same id.

Hence this module: one function, so a surface folding the stream by recipient reads the same
answer as every other, and the ~6,000 report rows do not all attribute themselves to triage. It
is a READER — nothing here writes, and the stream's own shape is untouched, which is what keeps
the round trip intact while the campaign proceeds above it.
"""

from __future__ import annotations

from . import Hook, split_addressee

#: What `concerns` returns for a report nobody was addressed: the triage queue's own name, the
#: same spelling the addressee uses, so a caller grouping by this value needs no special case.
TRIAGE = "triage"


def _addressed(hook: Hook) -> str:
    """The routine an addressee names, or "" — never the literal `triage`."""
    kind, name = split_addressee(hook.addressee)
    return name if kind == "routine" else ""


def concerns(hook: Hook, filings: dict[str, str] | None = None) -> str:
    """The routine this report row is ABOUT, or `TRIAGE` when it is addressed to nobody.

    `filings` maps report id → recipient, as `recipients()` builds it from the same stream. It is
    what answers a lifecycle row that names no `to`: the fact belongs to the report, and the
    report's recipient is on its filing row. Without it such a row reads as triage, which is the
    defect this module exists to avoid — so a caller folding a whole stream passes it.
    """
    if hook.source != "report":
        return _addressed(hook) or TRIAGE
    payload = hook.payload or {}
    if payload.get("event"):
        # a lifecycle fact — `event` is read only to say THIS IS one. Its own `to` first (the
        # fold that wrote it knew the recipient), then the filing's for the same id.
        to = str(payload.get("to") or "")
        return to or (filings or {}).get(hook.id, "") or TRIAGE
    return _addressed(hook) or TRIAGE


def recipients(hooks: list[Hook]) -> dict[str, str]:
    """Report id → the routine its FILING addressed, for every filing in `hooks`.

    Built in one pass over the stream the caller already has, because that is the only place the
    answer exists for a lifecycle row. A report FILED again under the same id (a correction) is
    the later fact, so the last filing wins — the same rule every other fold of this append-only
    stream follows.
    """
    out: dict[str, str] = {}
    for hook in hooks:
        if hook.source != "report" or (hook.payload or {}).get("event"):
            continue
        if name := _addressed(hook):
            out[hook.id] = name
    return out


def by_recipient(hooks: list[Hook]) -> dict[str, list[Hook]]:
    """The report rows of `hooks` grouped by whom they concern, filings and lifecycle alike.

    The fold F945 measured as impossible over the raw stream: every delivery would have landed
    under `triage`. Order inside each group is the stream's own, which is chronological.
    """
    filings = recipients(hooks)
    out: dict[str, list[Hook]] = {}
    for hook in hooks:
        if hook.source != "report":
            continue
        out.setdefault(concerns(hook, filings), []).append(hook)
    return out
