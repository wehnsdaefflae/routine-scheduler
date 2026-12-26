"""What the engine's deterministic gates WOULD have done over an archived run, with no model call:
the reminder patterns and the stages' exit checks (`gatereplay_assists` has the rule assists).

PURE: parsed event rows and definitions in, a plain report out. It asks the engine's own code
for every match target, pattern test and path match, so the replay cannot drift from the live
gate. What the archive cannot answer is `unknown`, which refutes nothing.

One approximation: a reminder's hold. Live, only the re-emit of a held action runs; here a match
`would_hold` unless the same reminder's previous match on that same action did.
"""

from __future__ import annotations

from dataclasses import dataclass

from rsched.engine.actions import writeform
from rsched.engine.actions.canon import canon
from rsched.engine.finish import exitchecks
from rsched.engine.observations.outcome import is_failure
from rsched.engine.observations.render import format_observation
from rsched.messages import channels
from rsched.reminders import store
from rsched.runs import fileactivity
from rsched.runs.transcript import is_performed

#: An exit check's verdict on one archived run.
PASSED = "passed"
REFUTED = "refuted"
UNKNOWN = "unknown"

#: The file ops a `written_this_run` check counts, in `fileactivity.touched`'s vocabulary.
WRITE_OPS = ("writes", "edits")


@dataclass(frozen=True)
class Turn:
    """One archived turn: the action, the observation it got (empty when the transcript holds
    none), and whether a person had spoken since the turn before.
    """

    index: int
    action: dict
    observation: dict
    user_reply: bool = False

    @property
    def first(self) -> bool:
        """Was this the run's opening turn, by `turn:first`'s own test?"""
        return self.index <= 1


def user_spoke(event: dict) -> bool:
    """Is this event the person speaking to the run, as the live run counts it
    (`ctx.user_replies`)? An answer and a typed command are, and a delivered message is when its
    channel is the user's. Two that are recorded as the same event never are: an engine note,
    and what waited in the inbox at boot, which is part of the run's opening prompt.
    """
    if event.get("type") == "answer":
        return True
    if event.get("type") != "user_injection":
        return False
    payload = event.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    if payload.get("command"):
        return True
    if payload.get("boot") or payload.get("source") == "engine":
        return False
    return channels.user_authored(str(payload.get("via") or ""))


def turns(events: list[dict]) -> list[Turn]:
    """The archived turns, in order — each action paired with the observation that answered it.

    An action whose observation the transcript does not hold (the run died, the leg was cut) is
    still a turn: its pre-execution gates ran, and those are exactly the ones that can hold.
    """
    rows: list[Turn] = []
    action: dict | None = None
    index = 0
    reply = False       # consumed by the NEXT action: a reply lands between two turns
    arrived = False

    def flush(observation: dict) -> None:
        nonlocal action
        if action is not None:
            rows.append(Turn(index, action, observation, arrived))
        action = None

    for ev in events:
        etype = str(ev.get("type") or "")
        payload = ev.get("payload")
        payload = payload if isinstance(payload, dict) else {}
        if user_spoke(ev):
            reply = True
        elif etype == "assistant_action":
            flush({})
            turn = ev.get("turn")
            index = int(turn) if isinstance(turn, int) else index + 1
            # with its marks restored, so a replayed turn renders the string the live one did
            action, arrived, reply = writeform.restored(ev), reply, False
        elif etype == "observation" and not is_performed(payload):
            flush(payload)
    flush({})
    return rows


def targets(turn: Turn) -> list[tuple[str, str]]:
    """`(trigger kind, match target)` for every reminder kind this turn offered a target to.

    The kinds and targets are built as `engine/reminders/layer.py` builds them. A finish gets no
    ordinary observation, so it offers its action string and `turn:finish` only.
    """
    action = turn.action
    out: list[tuple[str, str]] = [("action", canon(action))]
    if str(action.get("kind") or "") == "finish":
        out.append(("turn:finish", f"turn:finish\n{action.get('summary') or ''!s}"))
        return out
    text = format_observation(turn.observation) if turn.observation else ""
    out.append(("result", text))
    out.append(("prose", str(action.get("say") or "")))
    out += [(f"turn:{moment}", f"turn:{moment}\n{text}") for moment in moments(turn)]
    return out


def moments(turn: Turn) -> list[str]:
    """Which special moments this turn WAS — usually none (`hooks.model.TURN_MOMENTS`)."""
    out: list[str] = []
    if turn.first:
        out.append("first")
    if str(turn.action.get("kind") or "") == "ask_user":
        out.append("question")
    if turn.user_reply:
        out.append("answer")
    if turn.observation and is_failure(turn.observation):
        out.append("error")
    return out


def replay_reminders(rows: list[Turn], reminders: list[store.Reminder]) -> list[dict]:
    """What each reminder would have done over these turns — one row per reminder, whether it
    fired or not: a pattern that fires nowhere is a finding. Several kinds matched on one turn
    are one fire, as the engine renders them on one line.
    """
    fires: dict[str, list[dict]] = {r.id: [] for r in reminders}
    holds: dict[str, int] = dict.fromkeys(fires, 0)
    held: set[tuple[str, str]] = set()
    for turn in rows:
        action = canon(turn.action)
        matched: dict[str, list[str]] = {}
        for kind, target in targets(turn):
            for hit in store.matching(reminders, target, kind):
                matched.setdefault(hit.id, []).append(kind)
        for rid, kinds in matched.items():
            if rid not in fires:                 # a match on an id not in the set replayed
                continue
            holding = "action" in kinds
            would_hold = holding and (rid, action) not in held
            if would_hold:
                held.add((rid, action))
                holds[rid] += 1
            elif holding:
                held.discard((rid, action))      # the re-emit ran, so the next match holds
            fires[rid].append({"turn": turn.index, "kinds": kinds,
                               "action": action, "would_hold": would_hold,
                               "already_held": holding and not would_hold})
    return [{"id": r.id, "kind": r.kind, "regex": r.regex, "scope": r.scope,
             "holds": r.holds, "fires": fires[r.id], "fire_count": len(fires[r.id]),
             "hold_count": holds[r.id]}
            for r in reminders]


def written(rows: list[Turn]) -> list[str]:
    """Every path a file action of these turns wrote or edited successfully, read as the run's
    own file record reads it (`runs.fileactivity`).
    """
    out: list[str] = []
    for turn in rows:
        for path, op, failed, _bytes in fileactivity.touched(turn.observation):
            if path and not failed and op in WRITE_OPS:
                out.append(path)
    return out


def replay_exit_checks(rows: list[Turn], checks: list[dict]) -> list[dict]:
    """What each declared exit check would have answered over this run — one row per check, in
    declaration order, with the verdict, the evidence and the declaration.

    Only `written_this_run` is decidable from an archive. `state` and `script` read the
    filesystem as it is NOW, which says nothing about the tree the run finished against.
    """
    paths = written(rows)
    out: list[dict] = []
    for check in checks:
        kind = str(check.get("check") or "")
        row: dict = {"check": kind, "declaration": dict(check)}
        if stage := str(check.get("stage") or ""):
            row["stage"] = stage
        if kind not in exitchecks.KINDS:
            row |= {"verdict": UNKNOWN,
                    "evidence": f"`{kind}` is not a check kind this engine answers"}
        elif kind != "written_this_run":
            row |= {"verdict": UNKNOWN,
                    "evidence": f"a `{kind}` check reads the filesystem as it is now, not the "
                                f"tree the archived run finished against"}
        else:
            row |= _written_verdict(check, paths)
        out.append(row)
    return out


def _written_verdict(check: dict, paths: list[str]) -> dict:
    """One `written_this_run` declaration against the paths this run wrote. One naming no path
    is satisfied, as it is live: it can refute nothing.
    """
    want = str(check.get("path") or "")
    if not want:
        return {"verdict": PASSED, "evidence": "the declaration names no path"}
    for got in paths:
        if exitchecks.matches_path(want, got):
            return {"verdict": PASSED, "evidence": f"`{got}` was written this run"}
    return {"verdict": REFUTED,
            "evidence": f"no file action of this run wrote or edited `{want}`"}


def replay(events: list[dict], *, reminders: list[store.Reminder] | None = None,
           checks: list[dict] | None = None) -> dict:
    """The report for one archived transcript: `{turns, reminders, exit_checks}`."""
    rows = turns(events)
    return {"turns": len(rows),
            "reminders": replay_reminders(rows, list(reminders or [])),
            "exit_checks": replay_exit_checks(rows, list(checks or []))}
