"""OFFLINE REPLAY of the engine's deterministic gates over an archived transcript — what each
gate WOULD have done, computed without a single model call.

A harness change (a reminder regex curated in the library, a stage's `outputs:` declaration, a
rule's relevance trigger) is deployed blind: the only evidence it was an improvement arrives one
run at a time, on live runs, as holds that should not have fired and refutations nobody wanted.
A transcript already holds everything a DETERMINISTIC gate needs — the action it would have
matched, the observation that came back, the files the run wrote — so the same decision can be
recomputed over the runs that already happened. That makes the archive a regression suite: change
a pattern, replay it over a few hundred stored turns, and read the holds it gains and loses
before any run pays for them.

The layer boundary this module keeps:

- it is PURE. Input is a transcript's parsed event rows (`engine/transcript.read_events`) plus
  the definitions to replay; output is a plain report. It opens nothing, so it is importable
  from the suite, which may not read the live instance's homes (`tests/production_guard`).
- it REPLAYS the engines rather than restating them. The match target of an action is
  `actionschema.canon`, of an observation `observations.render.format_observation`; a pattern is
  tested through `reminders.matching`; a declared output's path is matched with
  `exitchecks.matches_path` and read from the same per-observation parse the run's own file
  record uses (`readmodels/fileactivity.touched`). A second implementation of any of those would
  make the replay agree with yesterday's engine and nothing else.

Where the archive genuinely cannot answer, the verdict is `unknown` and says why — the one rule
the engine's own sensors inherit from the run gate (`engine/exitchecks`): a check may refute a
claim only when it KNOWS the output is missing. A `state` or `script` check reads the filesystem
as it is NOW, which says nothing about the tree the archived run finished against, so an offline
replay of one is not a pass and not a refutation.

Two approximations are deliberate, because the alternative is replaying the whole run loop:

- the HOLD BUDGET. Live, a reminder holds every action it matches, and only the re-emit of the
  held action runs (`engine/loop/hold.py`). Here a match is `would_hold` unless the same reminder
  already held that action string and it has not recurred since — the re-emit it lets through
  (`already_held`). The archived run chose its re-emits under the policy it ran on.
- `turn:answer`. Live, the moment fires when the run's user-reply counter moved; here it fires on
  the turn whose observation follows a stored `answer` or `user_injection` event, which is where
  that counter moved.
"""

from __future__ import annotations

from dataclasses import dataclass

from rsched.engine.actions import writeform
from rsched.engine.actions.actionschema import canon
from rsched.engine.finish import exitchecks
from rsched.engine.observations.outcome import is_failure
from rsched.engine.observations.render import format_observation
from rsched.reminders import store
from rsched.runs import fileactivity

#: A gate's verdict on one archived run. `unknown` is a first-class answer, not a failure: it is
#: what the archive cannot settle, and it refutes nothing (see the module docstring).
PASSED = "passed"
REFUTED = "refuted"
UNKNOWN = "unknown"

#: The transcript events that mean a user reply reached the run — what `turn:answer` watches.
REPLY_EVENTS = ("answer", "user_injection")

#: The file ops a `written_this_run` check counts, in `fileactivity.touched`'s vocabulary.
WRITE_OPS = ("writes", "edits")


@dataclass(frozen=True)
class Turn:
    """One archived turn as a replay needs it: the action, the observation it got, and the two
    facts about WHEN it happened that no payload carries (was a reply waiting, was it the
    opening turn).
    """

    index: int
    action: dict
    observation: dict
    user_reply: bool = False

    @property
    def first(self) -> bool:
        """Was this the opening turn of the run? (`turn:first`'s own test)"""
        return self.index <= 1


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
        if etype in REPLY_EVENTS:
            reply = True
        elif etype == "assistant_action":
            flush({})
            turn = ev.get("turn")
            index = int(turn) if isinstance(turn, int) else index + 1
            # with its MARKS restored (D342), so a replayed turn renders the string the live
            # turn rendered and a pattern tuned on one cannot miss the other
            action, arrived, reply = writeform.restored(ev), reply, False
        elif etype == "observation":
            flush(payload)
    flush({})
    return rows


def targets(turn: Turn) -> list[tuple[str, str]]:
    """`(trigger kind, match target)` for every reminder kind this turn offered a target to.

    The kinds and their targets are `reminders.store.KINDS` as `engine/reminders/layer.py` builds
    them: the canonical action string before the action runs, the rendered observation after it, the
    turn's own prose, and the special moments as `turn:<moment>` plus that text. A finish
    produces no ordinary observation, so it offers its action string and `turn:finish` only.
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
    fired or not, because a pattern that fires NOWHERE is the finding a curator came for.

    A reminder that matched several kinds on one turn is one fire, as the engine renders it one
    line however many of its targets matched.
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
    """Every path a file ACTION of these turns wrote or edited successfully.

    The run's own file record (`readmodels/fileactivity`) reads an observation exactly this way,
    so a path this misses is a path the live check missed too.
    """
    out: list[str] = []
    for turn in rows:
        for path, op, failed, _bytes in fileactivity.touched(turn.observation):
            if path and not failed and op in WRITE_OPS:
                out.append(path)
    return out


def replay_exit_checks(rows: list[Turn], checks: list[dict]) -> list[dict]:
    """What each declared exit check would have answered over this run — one row per check, in
    declaration order, carrying the verdict, the evidence and the declaration it came from.

    Only `written_this_run` is decidable from an archive: it reads the transcript's own account
    of what the run wrote, which is exactly what is stored. `state` and `script` read the
    filesystem as it is now, so they come back `unknown` — the engine's rule that a check which
    cannot know refutes nothing, applied to a run that finished long ago.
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
    """One `written_this_run` declaration against the paths this run wrote.

    A declaration naming no path is what the live check calls satisfied (it can refute nothing),
    and the path match is the engine's own tail match, so `state/a.json` is never satisfied by a
    write to `state/a.json.bak`.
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
    """The whole report for one archived transcript: `{turns, reminders, exit_checks}`.

    A dict, not prose, because the caller that matters is a diff — the same report before and
    after a pattern changes is the regression result.
    """
    rows = turns(events)
    return {"turns": len(rows),
            "reminders": replay_reminders(rows, list(reminders or [])),
            "exit_checks": replay_exit_checks(rows, list(checks or []))}


def summary(report: dict) -> list[str]:
    """The report as lines a person reads — one per reminder, one per check, and nothing else.

    Kept beside the report rather than in the caller: every caller wants the same lines, and a
    second renderer would be the one that drifts.
    """
    lines: list[str] = [f"{report.get('turns', 0)} turns replayed"]
    lines += [f"reminder {row['id']} ({row['kind']}): {row['fire_count']} fires, "
              f"{row['hold_count']} would have held"
              for row in report.get("reminders") or []]
    for row in report.get("exit_checks") or []:
        where = row.get("stage") or row["declaration"].get("path") or ""
        lines.append(f"check {row['check']}{f' [{where}]' if where else ''}: "
                     f"{row['verdict']} — {row['evidence']}")
    return lines
