"""A run's backgrounded calls: started in a thread, cancelled, delivered, settled at run end.

The turn that starts a call returns at once with a handle; the real observation is appended at a
later turn boundary, tagged with it. Only a read or a fetch may be backgrounded
(`core.actionkinds.BACKGROUNDABLE_KINDS`): its only effect is its observation, so no later action
can read state it has not written yet. Every call-time gate has run on the STARTING turn — a
thread cannot ask anyone anything, so the flag defers the work, never the decision. Every record
is an `observation` event carrying `background` and `handle`.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from rsched.endpoints import instrument
from rsched.engine.actions import executor, scriptcall
from rsched.engine.actions.canon import brief_value
from rsched.engine.files import mediaops
from rsched.engine.loop.run_context import RunContext
from rsched.engine.observations.render import live_observation

from . import booking, wording

if TYPE_CHECKING:
    from rsched.engine.loop.loop import EngineLoop

#: The purpose tag an abandoned background call's in-flight model calls are closed under.
BACKGROUND_PURPOSE = "background action"

#: The backgroundable kinds whose WORK a cancel can stop: they run through
#: `process.run_jailed`, which polls a cancel check inside its wait and terminates the
#: command's process group. Every other kind runs inside the interpreter, which has no
#: interruption point, so a cancel there stops only the delivery.
STOPPABLE_KINDS = ("util", "script", "shell")

# THERE IS NO CONCURRENCY CAP, and that is a decision rather than an omission: the run's own
# turn budget is already the practical limit. The case for a cap (every pending call is a live
# thread booking against the run's budgets) was heard and decided against.

#: How long a FINISHING run waits for calls still in flight, all of them together — short,
#: because a conversation's reply renders from the finish.
SETTLE_SECONDS = 5.0


@dataclass(eq=False)
class Pending:
    """One backgrounded action: the thread running it and where its observation lands."""

    handle: str
    kind: str
    brief: str
    turn: int                                   # the turn that STARTED it
    thread: threading.Thread
    result: dict = field(default_factory=dict)  # written by the thread, read after it is done
    #: Set by a cancel to stop the WORK; only `STOPPABLE_KINDS` are given a context reading it.
    stop: threading.Event = field(default_factory=threading.Event)

    @property
    def done(self) -> bool:
        return not self.thread.is_alive()

    @property
    def stoppable(self) -> bool:
        """Can a cancel stop this call's WORK, or only its delivery?"""
        return self.kind in STOPPABLE_KINDS


def runner(kind: str) -> Callable[[dict, Any], dict]:
    """The callable that executes `kind`: the thread's here, and the foreground's behind its
    secret gate (`route._route`), so the two paths cannot pick different ones.

    `script` is absent from `executor.DISPATCH` on purpose, because its secret gate must run
    first, so its handler is named here.
    """
    return scriptcall.do_script if kind == "script" else executor.dispatch


def configure(loop: EngineLoop) -> None:
    """This layer's run state, built once at loop construction."""
    loop.background = BackgroundCalls(loop)


class BackgroundCalls:
    """The calls ONE run has in flight. `pending` keeps a landed call until a turn boundary
    delivers it, so it is what `wait` and `children` read.
    """

    def __init__(self, loop: EngineLoop) -> None:
        self._loop = loop
        self._started = 0
        self._late = booking.LateSpend()
        self.pending: list[Pending] = []

    def start(self, action: dict, ctx: RunContext) -> dict:
        """Run `action` in a thread and return the *started* observation for this turn.

        No transcript event here: this observation is RETURNED, and the loop's `_observe` is the
        single writer of an action's own.
        """
        kind = action["kind"]
        dispatch = runner(kind)
        self._started += 1
        handle = f"bg{self._started}"
        flagless = {k: v for k, v in action.items() if k != "background"}

        def work() -> None:
            try:
                call.result = dispatch(flagless, thread_ctx) or {}
            except Exception as exc:
                # worded as `route.dispatch_action` words a synchronous one
                call.result = {
                    "kind": kind, "engine_error": True,
                    "error": f"{type(exc).__name__}: {exc} — raised by the handler while running "
                             "in the background. Do not repeat the identical action; work around "
                             "it, and report it if the task depends on it."}

        call = Pending(handle=handle, kind=kind, brief=str(brief_value(action))[:120],
                       turn=ctx.turn,
                       # the NAME is load-bearing: it is where this thread's spend is parked
                       thread=threading.Thread(target=work, name=booking.parking_key(handle),
                                               daemon=True))
        thread_ctx = _cancellable_ctx(ctx, call) if call.stoppable else ctx
        self.pending.append(call)
        call.thread.start()
        return {"kind": kind, "background": True, "handle": handle, "started": True,
                "brief": call.brief, "note": wording.started_note(handle, kind)}

    def cancel(self, handle: str) -> dict:
        """Stop DELIVERING a call's observation (`kill handle=…`) — and, for `STOPPABLE_KINDS`,
        its work too; the observation says which of the two happened.

        The call leaves the live list at once, so a late landing cannot be delivered, and what
        it spent still books: unbooking it would make a cancelled call free.
        """
        wanted = str(handle or "").strip()
        call = next((p for p in self.pending if p.handle == wanted), None)
        if call is None:
            return {"kind": "kill", "handle": wanted,
                    "error": wording.unknown_handle(wanted, self.pending)}
        self.pending = [p for p in self.pending if p is not call]
        call.stop.set()       # first, so the subprocess starts dying while we record
        ctx = self._loop.ctx
        spent = booking.book(ctx, call.handle)
        landed = call.done
        if not landed:        # it has parked no reading yet, and nothing iterates it any more
            self._late.owe(call.handle, call.kind)
        stopped_work = call.stoppable and not landed
        self._record(call, spent, turn=ctx.turn, cancelled=True, had_landed=landed,
                     stopped_work=stopped_work,
                     note=wording.cancelled_record(landed=landed, stopped_work=stopped_work))
        return {"kind": "kill", "handle": call.handle, "cancelled": True,
                "background_kind": call.kind, "brief": call.brief,
                "had_landed": landed, "stopped_work": stopped_work,
                "in_flight": [p.handle for p in self.pending],
                "note": wording.cancelled_note(call, landed=landed, stopped_work=stopped_work,
                                               in_flight=len(self.pending))}

    def collect(self) -> None:
        """At a turn boundary, where the message list may be appended to: deliver the real
        observation of every call that landed, and book what each spent.
        """
        loop, ctx = self._loop, self._loop.ctx
        self._late.sweep(ctx)
        landed = [p for p in self.pending if p.done]
        self.pending = [p for p in self.pending if p not in landed]
        for call in landed:
            spent = booking.book(ctx, call.handle)
            # `turn + 1`: a boundary runs before the turn it opens is counted, and the stamp
            # must name the turn that reads the message appended below
            self._record(call, spent, turn=ctx.turn + 1, result=call.result)
            loop.messages.append({"role": "user", "content": wording.landed_message(
                call, call.turn, live_observation(dict(call.result), ctx))})

    def settle(self) -> str:
        """At run end: give calls still in flight a moment to land, record every one of them, and
        return the line the run's SUMMARY owes its reader about what was never read.

        One that LANDED is recorded `unread`, under the keys `collect` writes. One still RUNNING
        is lost: a daemon thread dies without unwinding, so its open model calls are closed here
        or they would stay `running` forever.
        """
        ctx = self._loop.ctx
        self._late.sweep(ctx)      # the last boundary a cancelled call's reading can book at
        calls, self.pending = self.pending, []
        for call in calls:
            call.thread.join(timeout=SETTLE_SECONDS / len(calls))
        abandoned = [p for p in calls if not p.done]
        landed = [p for p in calls if p not in abandoned]
        for call in landed:
            self._record(call, booking.book(ctx, call.handle), turn=ctx.turn,
                         result=call.result, unread=True,
                         note="landed after the run's last turn — recorded here, never read by "
                              "the run")
        closed = instrument.abandon_open_calls(
            purpose=BACKGROUND_PURPOSE,
            error="the run ended before the background action finished") if abandoned else 0
        for call in abandoned:
            self._record(call, booking.book(ctx, call.handle), turn=ctx.turn, abandoned=True,
                         llm_calls_abandoned=closed,
                         note="the run ended before this background action finished; its result "
                              "is lost and nothing in the run read it")
        return wording.settle_note(unread=landed, abandoned=abandoned)

    def rows(self) -> list[dict[str, Any]]:
        """One row per live call for the `children` action, oldest first. `landed` is one that
        finished and is not delivered yet.
        """
        return [{"handle": p.handle, "kind": p.kind, "brief": p.brief, "started_turn": p.turn,
                 "state": "landed" if p.done else "running", "stoppable": p.stoppable}
                for p in self.pending]

    def _record(self, call: Pending, spent: dict, *, turn: int, result: dict | None = None,
                **facts: object) -> None:
        """One call's `observation` event: its result (media bytes stripped, as the loop strips
        its own) or just its kind, how it ended, and what it spent.
        """
        recorded = {"kind": call.kind} if result is None else mediaops.without_bytes(result)
        self._loop.ctx.transcript.event("observation", {
            **recorded, "background": True, "handle": call.handle, "started_turn": call.turn,
            **facts, **({"usage_booked": spent} if spent else {})}, turn=turn)


def _cancellable_ctx(ctx: RunContext, call: Pending) -> Any:
    """`ctx` with ONE thing changed: the cancel check reads this call's own stop event.

    `control.cancelled_for_turn` keys cancel intent by TURN, but a background call outlives its
    starting turn, so it prefers the `background_stop` this proxy carries. A proxy, not a
    mutated ctx (that would cancel the foreground call too) and not a copy (the transcript,
    meter and usage lock must be the SAME objects).
    """

    class _BackgroundCtx:
        background_stop = staticmethod(call.stop.is_set)

        def __getattr__(self, name: str) -> Any:
            return getattr(ctx, name)

        def __setattr__(self, name: str, value: Any) -> None:
            setattr(ctx, name, value)

    return _BackgroundCtx()
