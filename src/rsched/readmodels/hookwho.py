"""WHOM a hook row concerns — the one attribution every fold of the stream by recipient uses.

Step 1 of the "one stream, one page" campaign (F945) asked this of REPORT rows only, because
that was the fold the campaign's census needed. The answer generalises, and it has to: the
operator's ruling is that the hook stream SUBSUMES the Messages page, so the page must be able
to read the stream ENTIRE, and a reading that covers one source of six is not that page.

The attribution is one rule in three clauses, and the order is the whole content:

1. **The addressee, when it names a routine.** A report filed to `routine:<slug>`, an item
   observed about a routine's ledger, a cross-routine reminder — the row says whom it is for.
2. **A run addressee's own routine.** An injection is addressed `run:<routine>:<stamp>`: the
   row is for a live run, and what a reader groups by is the routine that run belongs to.
3. **A RELATIVE addressee through the row's ORIGIN** — and only a relative one. `self`,
   `parent` and `child:<label>` name no routine at all, by design: they are read from inside the
   run tree that minted them, so the row's own provenance is where its subject is written down.
   Measured over the live stream, every one of those rows carries `origin.routine`, so this
   clause attributes them rather than discarding them: without it the whole reminder layer folds
   into triage, which is how a reading of six sources comes to describe one.

   The narrowness is the content. Reading EVERY unattributed row through its origin instead
   would attribute a report filed to triage to the routine that filed it — which destroys the
   one thing triage means, nobody owns this yet. Anything else is `TRIAGE`.

A REPORT's lifecycle rows are the exception that shaped the module, and they keep their own
path. `delivered`, `retracted` and `superseded` all carry `addressee: triage` whatever the
report's recipient is, because the ledger projection is required to be INVERTIBLE
(`reportproj.rows_for(reportinv.hook_of_row(row)) == row`, pinned per row shape) and the
ledger's event rows carry no target field: inventing one in the addressee would make the round
trip emit a key the ledger never had. So the recipient of a lifecycle fact lives in the payload
(`to`) when the event names it, and otherwise only in the FILING row for the same id — which is
why the whole-stream fold takes the stream rather than a row.

`triage` and `operator` are returned as themselves. They are not routines, and a caller
grouping by this value wants them as their own groups: "nobody owns this yet" and "this one is
for the operator" are two of the readings the page exists to show, and collapsing either into a
routine's row would hide the only two queues a human has to act on.

Everything here is a READER. Nothing writes, and the stream's shape is untouched, which is what
keeps the projection's round trip intact while the campaign proceeds above it.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from rsched.hooks.model import Hook, split_addressee

#: What `concerns` returns for a row nobody was addressed: the triage queue's own name, in the
#: spelling the addressee uses, so a caller grouping by this value needs no special case.
TRIAGE = "triage"

#: And for a row addressed to the operator (an item carrying options, a proposal): the Decisions
#: page's own queue. Its own group for the same reason triage is — it names work for a person.
OPERATOR = "operator"

#: The addressee kinds that name no routine of their own and are read through the row's origin
#: instead: a reminder a run leaves ITSELF, and the run tree's two relative addresses.
RELATIVE_KINDS = ("self", "parent", "child")


def _addressed(hook: Hook) -> str:
    """The routine an addressee names, or "" — never a literal queue name.

    `run:<routine>:<stamp>` counts: an injection is addressed to a live RUN, and the routine
    that run belongs to is the first segment of its id. A run id is minted as `<slug>:<stamp>`
    in one place (`ids`), so reading the slug back off it is the inverse of that minting rather
    than a parse of someone's convention.
    """
    kind, name = split_addressee(hook.addressee)
    if kind == "routine":
        return name
    if kind == "run":
        return name.split(":", 1)[0] if ":" in name else ""
    return ""


def _origin_routine(hook: Hook) -> str:
    """The routine whose run produced the row, as the stream records it."""
    return str((hook.origin or {}).get("routine") or "")


def concerns(hook: Hook, filings: dict[str, str] | None = None) -> str:
    """The routine this row is ABOUT — else `OPERATOR`, else `TRIAGE`.

    `filings` maps report id → recipient, as `recipients()` builds it from the same stream. It
    is what answers a report lifecycle row that names no `to`: the fact belongs to the report,
    and the report's recipient is on its filing row. Without it such a row reads as triage,
    which is the defect this module exists to avoid — so a caller folding a whole stream passes
    it.
    """
    if hook.source == "report" and (hook.payload or {}).get("event"):
        # a lifecycle fact — `event` is read only to say THIS IS one. Its own `to` first (the
        # fold that wrote it knew the recipient), then the filing's for the same id.
        to = str((hook.payload or {}).get("to") or "")
        return to or (filings or {}).get(hook.id, "") or TRIAGE
    if named := _addressed(hook):
        return named
    kind, _name = split_addressee(hook.addressee)
    if kind == OPERATOR:
        return OPERATOR
    # The origin clause is reached ONLY by a RELATIVE addressee, and the narrowness is the
    # content: `self`, `parent` and `child:<label>` name no routine BY DESIGN, so the row's own
    # provenance is where its subject is written down. Letting any unattributed row fall through
    # to its origin instead reads `triage` as "the routine that filed it", which destroys the
    # one thing triage means — nobody owns this yet — and the suite says so on four rows.
    if kind in RELATIVE_KINDS:
        return _origin_routine(hook) or TRIAGE
    return TRIAGE


def recipients(hooks: Sequence[Hook]) -> dict[str, str]:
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


#: The three BANDS a recipient falls into, in the order a reader needs them. The stream's fold
#: by recipient is one row per recipient, and on the live instance that is 75 rows — two human
#: queues, ~32 routines the fleet still holds and ~41 recipients that are GONE (a retired
#: routine, a finished conversation run), as the live instance measured. As one list ordered by
#: weight those are interleaved, so the two queues somebody has to drain sit between dead
#: conversations, and the list cannot be read down the page. The band is what separates them.
QUEUE_BAND = "queue"        #: triage and the operator — work for a PERSON
LIVE_BAND = "live"          #: a routine this instance still holds
GONE_BAND = "gone"          #: a recipient the fleet no longer has: nothing will read these
BANDS = (QUEUE_BAND, LIVE_BAND, GONE_BAND)


def band(recipient: str, installed: Collection[str] = ()) -> str:
    """Which band a recipient belongs to, for a reader scanning the fold.

    `installed` is the CALLER's knowledge of the fleet — every routine the home holds, whatever
    its state, exactly as `item_counts.unroutable` takes it. Without it nothing can be judged
    gone, so every recipient that is not a queue reads `live`: an empty fleet means the caller
    has not said what the fleet is, never that the fleet is empty. A SWITCHED-OFF routine is
    live here on purpose — it exists, the operator can switch it back on, and its rows are
    still somebody's.
    """
    if recipient in (TRIAGE, OPERATOR):
        return QUEUE_BAND
    if installed and recipient not in installed:
        return GONE_BAND
    return LIVE_BAND


def by_recipient(hooks: Sequence[Hook]) -> dict[str, list[Hook]]:
    """EVERY row of `hooks` grouped by whom it concerns — every source, not only reports.

    The fold F945 measured as impossible over the raw stream: read off the addressee alone,
    every report delivery lands under `triage`, and so does every reminder, injection and
    run-tree hand-back the instance ever wrote. Order inside each group is the stream's own,
    which is chronological.
    """
    filings = recipients(hooks)
    out: dict[str, list[Hook]] = {}
    for hook in hooks:
        out.setdefault(concerns(hook, filings), []).append(hook)
    return out
