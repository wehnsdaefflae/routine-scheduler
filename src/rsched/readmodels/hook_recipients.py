"""Whom a row of the hook stream concerns: a routine, or one of the two queues a person drains.

A row is attributed by its addressee. Only a RELATIVE addressee (`self`, `parent`, `child`),
which names no routine by design, is read through the row's origin: reading any unattributed
row that way would hand a report nobody owns to the routine that filed it.

A report's lifecycle rows are the exception. They are all addressed to triage, because the
ledger's rows carry no target there and the projection must stay invertible, so their recipient
is the payload's `to`, else the one its FILING row addressed.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from rsched.hooks.model import Hook, split_addressee

from .items.facets import TRIAGE, is_installed

#: The group of rows addressed to the operator, in the addressee's own spelling (as `TRIAGE` is).
OPERATOR = "operator"
#: The two groups that are work for a PERSON, never folded into a routine's.
QUEUES = (TRIAGE, OPERATOR)

#: The addressee kinds that name no routine of their own.
RELATIVE_KINDS = ("self", "parent", "child")

QUEUE_BAND = "queue"        #: triage and the operator
LIVE_BAND = "live"          #: a routine this instance still holds
GONE_BAND = "gone"          #: a recipient the fleet no longer has: nothing will read its rows
#: The bands in the order a reader needs them.
BANDS = (QUEUE_BAND, LIVE_BAND, GONE_BAND)


def by_recipient(hooks: Sequence[Hook]) -> dict[str, list[Hook]]:
    """Every row of `hooks`, whatever its source, grouped by whom it concerns, in stream order."""
    filings = recipients(hooks)
    out: dict[str, list[Hook]] = {}
    for hook in hooks:
        out.setdefault(concerns(hook, filings), []).append(hook)
    return out


def recipients(hooks: Sequence[Hook]) -> dict[str, str]:
    """Report id → the routine its filing addressed; a report filed again keeps the last one."""
    return {hook.id: name for hook in hooks
            if hook.source == "report" and not _is_lifecycle(hook) and (name := _addressed(hook))}


def concerns(hook: Hook, filings: dict[str, str] | None = None) -> str:
    """The routine this row is about, else `OPERATOR`, else `TRIAGE`. Without `filings` (from
    `recipients`) a lifecycle row that names no `to` reads as triage.
    """
    if _is_lifecycle(hook):
        to = str((hook.payload or {}).get("to") or "")
        return to or (filings or {}).get(hook.id, "") or TRIAGE
    if named := _addressed(hook):
        return named
    kind, _name = split_addressee(hook.addressee)
    if kind == OPERATOR:
        return OPERATOR
    if kind in RELATIVE_KINDS:
        return str((hook.origin or {}).get("routine") or "") or TRIAGE
    return TRIAGE


def band(recipient: str, installed: Collection[str] = ()) -> str:
    """Which band a recipient falls into. `installed` is every routine the home holds, switched
    off or not; empty means the caller has not said, and then nothing is judged gone.
    """
    if recipient in QUEUES:
        return QUEUE_BAND
    return LIVE_BAND if is_installed(recipient, installed) else GONE_BAND


def _is_lifecycle(hook: Hook) -> bool:
    """Is this a later fact about a report (delivered, retracted, superseded), not its filing?"""
    return hook.source == "report" and bool((hook.payload or {}).get("event"))


def _addressed(hook: Hook) -> str:
    """The routine an addressee names, or "": `routine:<slug>`, or the slug a run id
    (`run:<slug>:<stamp>`) starts with.
    """
    kind, name = split_addressee(hook.addressee)
    if kind == "routine":
        return name
    if kind == "run" and ":" in name:
        return name.split(":", 1)[0]
    return ""
