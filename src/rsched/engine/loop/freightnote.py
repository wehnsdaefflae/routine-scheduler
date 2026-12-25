"""Freight a LIVE run may not consume, NAMED to it at every turn boundary.

A run drains only `LIVE_MESSAGE_VIAS` once it is going (`messages/channels.py`); everything else
(a decision answer, a sibling's report, a queued message, a trigger text) belongs to the
routine's NEXT FRESH run. Freight keeps arriving after the boot digest named what a leg may not
take — and a run never told that an answer landed asks the operator again. So such freight is
NAMED, never delivered: nothing is consumed or marked read. Once per FILE; `seed` counts what
boot already named, which is also this layer's rebuild on a resumed leg.
"""

from __future__ import annotations

from rsched.messages import channels, inbox

from . import enginenote

#: The lead line — phrased as an arrival, not as an instruction to drain anything.
LEAD = ("freight arrived in this routine's inbox while this run was working — it is addressed "
        "to this routine's NEXT FRESH RUN, so this run may not consume it")

#: What the run must do with the knowledge; the first clause is the point of the note.
TAIL = ("An answer sitting in inbox/ is ANSWERED — do not record it as still open or awaiting "
        "him, and do not ask him again. read_file the named file in inbox/ before describing "
        "any of it, and leave it there: the next fresh run consumes it.")


def configure(loop) -> None:
    """This layer's run state: the freight files already named to this run."""
    loop.freight_named = set()


def seed(loop) -> None:
    """Count whatever is ALREADY queued as named — `boot` calls this after the drain and
    before the digest, which names exactly this set.

    A fresh run drained everything, so it seeds nothing; a resumed leg seeds what its digest
    names — one statement, not two.
    """
    ctx = loop.ctx
    if ctx.depth > 0:
        return
    loop.freight_named.update(
        f["file"] for f in inbox.queued_freight(ctx.routine.dir,
                                                exclude_vias=channels.LIVE_MESSAGE_VIAS))


def line(item: dict) -> str:
    """One waiting file, named the way the boot digest names it."""
    if item.get("report"):
        return (f"- [report {item['report']} from {item['from'] or 'a sibling routine'} · "
                f"{item['file']}] {item['text']}")
    return f"- [{item['via'] or 'queued'} · {item['ts'][:16]} · {item['file']}] {item['text']}"


def note(items: list[dict]) -> str:
    """The note's full text — the lead, one line per waiting file, and what to do about it."""
    return f"{LEAD}:\n" + "\n".join(line(i) for i in items) + f"\n{TAIL}"


def at_boundary(loop) -> None:
    """Name freight that has arrived and that this run may not consume, once per file.

    A CHILD run has no routine inbox (the same depth rule `drain_injections` applies).
    """
    ctx = loop.ctx
    if ctx.depth > 0:
        return
    already = loop.freight_named
    fresh = [f for f in inbox.queued_freight(ctx.routine.dir,
                                             exclude_vias=channels.LIVE_MESSAGE_VIAS)
             if f["file"] not in already]
    if not fresh:
        return
    already.update(f["file"] for f in fresh)
    enginenote.append(loop, note(fresh), freight_named=[f["file"] for f in fresh])
