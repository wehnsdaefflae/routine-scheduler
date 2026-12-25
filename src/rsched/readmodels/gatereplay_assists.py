"""The rule-ASSIST half of the offline gate replay (D266): which of a routine's rule assists
would have fired in an archived run, beside which did.

The predicates are asked through their own code (`predicates.PREDICATES`) over a replay
situation rebuilt from the transcript up to each moment, exactly as `engine/assists/assist.py` would
ask them live: once per guard scope, at most one pre-finish deferral, the user-replies watermark
seeded at the first boundary, the failure tally through `outcome.failure_tally_key` before the
observation moment. A predicate whose answer depends on the WORLD as it stood then — a working
tree, the report store, the notes files — cannot be replayed from a transcript and is reported
`replayed: false` with the reason, never guessed.

Pure: events, assists and a context for the callee lookup in; rows out. Reading homes is the
CLI's (`cli/gate_replay.py`).
"""

from __future__ import annotations

from types import SimpleNamespace

from rsched.engine.assists.predicates import PREDICATES, Situation
from rsched.engine.assists.state import AssistState
from rsched.engine.loop.history import replay_messages
from rsched.engine.observations.outcome import failure_tally_key
from rsched.messages import channels

#: name -> why the transcript cannot answer it. Every predicate is in this table or replayed;
#: see REPLAYED for the other half.
NOT_REPLAYED: dict[str, str] = {
    "uncheckpointed-repo-write": "asks git about a working tree as it stood then",
    "unclosed-delivered-report": "reads the report store as it stood then",
    "notes-outgrew-memory": "reads the notes and memory files as they stood then",
    "outcome-questioned": "reads the run's whole transcript at the moment it asks",
    "thin-child-brief": "the child's composed brief is not in the record",
    "children-killed-at-end": "the close-out's kill count is not in the record",
    "work-cut-by-daemon-exit": "a daemon exit leaves no event of its own",
}

#: The predicates the transcript CAN answer. With NOT_REPLAYED it covers the registry exactly,
#: so a new predicate is classified the day it is added (`tests/test_gatereplay_assists.py`).
REPLAYED = frozenset({"repeated-failure", "capability-denied", "user-corrected",
                      "asks-piling-up", "rendered-output-unseen", "child-fell-short"})

#: name -> what the transcript leaves out of a predicate that IS replayed: a `lost` fire
#: there may be the unrecorded half rather than a regression.
PARTIAL: dict[str, str] = {
    "capability-denied": "a refusal at the validation seam leaves no transcript event; "
                         "only a refusal that came back as the observation replays",
}

#: The moment each live entry point asks at, in `engine/assists/assist.py`'s own words.
BOUNDARY, OBSERVATION = "boundary", "observation"
PRE_FINISH, CHILD_EXIT = "pre-finish", "child-exit"


def fired_keys(events: list[dict]) -> set[str]:
    """The assist keys this run's record names as fired — what `assist.rebuild` reads."""
    out: set[str] = set()
    for ev in events:
        if ev.get("type") in ("observation", "user_injection"):
            out.update(str(k) for k in (ev.get("payload") or {}).get("assists") or [])
    return out


class _Replay:
    """The loop and context state the replayed predicates read, advanced event by event."""

    def __init__(self, assists: list, callee_ctx) -> None:
        self.assists = [a for a in assists if a.predicate in REPLAYED]
        self.ctx = SimpleNamespace(turn=0, last_denial_turn=-1, user_replies=0, asks_deferred=0,
                                   server=getattr(callee_ctx, "server", None),
                                   routine=getattr(callee_ctx, "routine", None))
        self.loop = SimpleNamespace(ctx=self.ctx, failures={}, turn_records=[],
                                    assists=AssistState())
        self.callee_ctx = callee_ctx
        self.would: dict[str, int] = {}        # key -> the turn it would have fired at
        self.finish_deferred = False

    def ask(self, moment: str, situation: Situation) -> None:
        for a in self.assists:
            if a.moment != moment or a.key in self.would:
                continue
            try:
                hit = PREDICATES[a.predicate].check(situation)
            except Exception:  # noqa: S112 — a raising predicate did not fire, as live
                continue
            if hit:
                self.would[a.key] = int(self.ctx.turn or 0)

    def boundary(self) -> None:
        if self.loop.assists.user_replies is None:
            self.loop.assists.user_replies = self.ctx.user_replies   # the leg's arrival edge
        self.ask(BOUNDARY, Situation(loop=self.loop))
        self.loop.assists.user_replies = self.ctx.user_replies

    def observation(self, action: dict, obs: dict) -> None:
        from rsched.engine.finish.donothing import grounds_a_finish

        if grounds_a_finish(obs) and (key := failure_tally_key(self.callee_ctx, action, obs)):
            self.loop.failures[key] = self.loop.failures.get(key, 0) + 1
        self.ask(OBSERVATION, Situation(loop=self.loop, action=action, obs=obs))

    def finish(self, action: dict, events_before: list[dict]) -> None:
        if self.finish_deferred:
            return
        self.loop.turn_records = replay_messages(events_before)[2]
        before = set(self.would)
        self.ask(PRE_FINISH, Situation(loop=self.loop, action=action))
        self.finish_deferred = set(self.would) != before


def _user_spoke(payload: dict) -> bool:
    """Did this injection count as the person speaking (`ctx.user_replies`)? A typed command
    does; a delivered message does when its channel is the user's; an ENGINE NOTE, recorded as
    the same event with `source: engine`, never does.
    """
    if payload.get("command"):
        return True
    return payload.get("source") != "engine" and channels.user_authored(
        str(payload.get("via") or ""))


def replay(events: list[dict], assists: list, callee_ctx=None) -> list[dict]:
    """One row per assist: `would` (the turn it would have fired at, or None), `did` (the
    record names it fired), `replayed` and, when not, `why`.
    """
    state = _Replay(assists, callee_ctx)
    pending: dict | None = None
    for i, ev in enumerate(events):
        etype, payload = ev.get("type"), ev.get("payload") or {}
        if etype == "user_injection" and payload.get("replay") is False:
            state.loop.assists.user_replies = None   # a resumed leg's framing: a new arrival edge
        elif etype == "answer" or (etype == "user_injection" and _user_spoke(payload)):
            state.ctx.user_replies += 1     # a blocking answer IS the user's next message
        elif etype == "question" and payload.get("mode") == "deferred":
            state.ctx.asks_deferred += 1
        elif etype == "assistant_action":
            turn = ev.get("turn")
            state.ctx.turn = turn if isinstance(turn, int) else state.ctx.turn + 1
            state.boundary()        # what fires here lands before this turn's action
            pending = payload
            if payload.get("kind") == "finish":
                state.finish(payload, events[:i])
        elif etype == "observation" and pending is not None and payload.get("kind") != "finish":
            state.observation(pending, payload)
            pending = None
        elif etype == "child_end":
            state.ask(CHILD_EXIT, Situation(loop=state.loop, child=payload))
    did = fired_keys(events)
    rows = []
    for a in assists:
        row = {"key": a.key, "rule": a.rule, "predicate": a.predicate, "moment": a.moment,
               "would": state.would.get(a.key), "did": a.key in did}
        why = (NOT_REPLAYED.get(a.predicate) or PARTIAL.get(a.predicate)
               or ("" if a.predicate in REPLAYED else "this engine has no such predicate"))
        rows.append({**row, "replayed": a.predicate in REPLAYED,
                     **({"why": why} if why else {})})
    return rows


def totals(per_run: list[list[dict]]) -> list[dict]:
    """Per assist over every replayed run: how often it would fire, did fire, and the runs where
    the two differ (`gained`: would and did not; `lost`: did and would not).
    """
    out: dict[str, dict] = {}
    for rows in per_run:
        for r in rows:
            t = out.setdefault(r["key"], {"key": r["key"], "predicate": r["predicate"],
                                          "replayed": r["replayed"], "runs": 0, "would": 0,
                                          "did": 0, "gained": 0, "lost": 0,
                                          **({"why": r["why"]} if "why" in r else {})})
            would = r["would"] is not None
            t["runs"] += 1
            t["would"] += would
            t["did"] += r["did"]
            t["gained"] += would and not r["did"]
            t["lost"] += r["did"] and not would and r["replayed"]
    return list(out.values())
