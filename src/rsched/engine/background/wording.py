"""Every sentence a run, or its summary, reads about its backgrounded calls.

Prompt surface, kept apart from the thread lifecycle in `calls.py`. The promise a cancel makes
differs by kind, and the two ways a result goes unread differ in what a reader can do about
them, so each case has its own sentence and none is folded into another.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol


class Call(Protocol):
    """What wording needs of a call — `calls.Pending` satisfies it."""

    handle: str
    kind: str
    brief: str


def brief_list(calls: Sequence[Call]) -> str:
    """One phrase per call — its handle, its kind and what it was doing. The one spelling: a
    handle written two ways reads as two different calls.
    """
    return "; ".join(f"`{c.handle}` ({c.kind}: {c.brief})" for c in calls)


def started_note(handle: str, kind: str) -> str:
    """What the turn that started a call is told."""
    return (f"STARTED IN THE BACKGROUND as `{handle}` — this turn is yours again. The "
            f"real observation of this {kind} is appended at a later turn "
            f"boundary, tagged `{handle}`. Do not re-run it, and do not take an action "
            f"whose correctness depends on its result until it lands; anything else "
            f"you can do now, do now.")


def unknown_handle(handle: str, live: Sequence[Call]) -> str:
    """Why a cancel found nothing: the common case first, then the handles that ARE valid."""
    return (f"no background call `{handle}` is in flight — it has already landed (its "
            f"observation was appended at a turn boundary, tagged with its handle) or "
            f"the handle is not one this run started."
            + (f" In flight now: {brief_list(live)}." if live else
               " This run has nothing in flight."))


def cancelled_note(call: Call, *, landed: bool, stopped_work: bool, in_flight: int) -> str:
    """What the run is told a cancel did — to the delivery, to the work, and to the spend."""
    if landed:
        work = "It had already finished, so its result existed and was dropped."
    elif stopped_work:
        work = (f"The WORK IS BEING STOPPED: a backgrounded {call.kind} runs as a "
                "subprocess, and its whole process group is terminated inside the wait "
                "the engine was already performing.")
    else:
        work = (f"The WORK IS NOT STOPPED — a backgrounded {call.kind} runs inside "
                "the interpreter, which Python gives no way to interrupt, so it runs to "
                "its own end with nobody reading it.")
    return (f"`{call.handle}` will NOT deliver its observation; it is off the live "
            f"list ({in_flight} still in flight). {work}"
            " What it spent is booked against this run either way.")


def cancelled_record(*, landed: bool, stopped_work: bool) -> str:
    """The same cancel as the transcript's own row tells it."""
    return ("the run cancelled this background call; its result was not delivered"
            + (" (it had already finished — the work was done, the answer was dropped)"
               if landed else
               "; its command's process group was terminated" if stopped_work else
               " and the work it started runs to its own end unread"))


def landed_message(call: Call, turn: int, observation: str) -> str:
    """The message that delivers a landed call's real observation."""
    return (f"BACKGROUND RESULT — `{call.handle}` ({call.kind}: {call.brief}), "
            f"started on turn {turn}, has finished. This is its real observation:\n"
            + observation)


def status_lines(rows: list[dict[str, Any]]) -> list[str]:
    """`BackgroundCalls.rows` as the `children` observation lists them."""
    return [f"- {r['handle']} [{r['kind']}] {r['state']}"
            + (f" · started turn {r['started_turn']}" if r.get("started_turn") else "")
            + (f" · {r['brief']}" if r.get("brief") else "")
            + ("" if r.get("stoppable") else " · kill stops only its delivery")
            for r in rows]


def settle_note(*, unread: Sequence[Call], abandoned: Sequence[Call]) -> str:
    """The run summary's account of what this run never read — "" when it read everything.

    The run concluded without this evidence and cannot flag what it never saw, so the engine
    does. A landed call's result EXISTS and can be read, so it goes first; an abandoned one's is
    gone.
    """
    lines: list[str] = []
    if unread:
        lines.append(
            f"[{len(unread)} background action(s) LANDED after this run's last turn and were "
            f"never read: {brief_list(unread)}. Their results are NOT lost — each is recorded "
            "in the transcript as an `unread` observation — but no turn of this run saw them, "
            "so anything concluded above was concluded without them.]")
    if abandoned:
        lines.append(
            f"[{len(abandoned)} background action(s) still running at run end: "
            f"{brief_list(abandoned)}. Their results are lost — nothing in this run read them, "
            "and nothing recorded them.]")
    return "\n".join(lines)
