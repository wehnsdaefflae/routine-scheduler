"""The `goal` action — a run keeping its GOALS: list, set, add, change, check, drop.

Every verb answers with the whole ledger after it, carried as data (`ledger`) for `goals.replay`; a
refusal changes nothing and carries none. `set`/`add` need words the person wrote to this run,
`change`/`drop` words they wrote AFTER the goal's own, so a goal cannot be quietly abandoned
because it got hard. `check` meets the finish's judge and spends its once-per-line budget: a
refuted check leaves the goal open ONCE, a repeat stands with the objection recorded.
"""

from __future__ import annotations

from pathlib import Path

from rsched.engine.finish import verifier
from rsched.messages import questions
from rsched.runs import runkind

from . import goals, personwords

# Every import stays at module scope: a deferred one would resolve from disk mid-run, where a
# release may have landed since boot.

VERBS = ("list", "set", "add", "change", "check", "drop")


def field_problems(obj: dict) -> list[str]:
    """The shape a `goal` action must have — grammar only, so a malformed call is corrected
    inside the schema-retry cycle; existence and grounding are the handler's to judge.
    """
    verb = str(obj.get("verb") or "")
    if verb not in VERBS:
        return [f"kind=goal requires 'verb' to be one of {list(VERBS)}"]
    out = []
    gid = str(obj.get("id") or "")
    if verb in ("change", "check", "drop") and not goals.ID_RE.match(gid):
        out.append(f"kind=goal verb={verb} requires 'id' — the goal's id, like b1")
    items = obj.get("goals")
    if verb in ("set", "add", "change"):
        if not isinstance(items, list) or not items:
            out.append(f"kind=goal verb={verb} requires 'goals' — [{{text, quote}}, …]")
        elif any(not isinstance(i, dict) or not str(i.get("text") or "").strip()
                 or not str(i.get("quote") or "").strip() for i in items):
            out.append("kind=goal: every entry of 'goals' needs a non-empty 'text' (the end "
                       "state) AND 'quote' (the person's own words it came from)")
        elif verb == "change" and len(items) != 1:
            out.append("kind=goal verb=change takes exactly ONE entry in 'goals' — the new "
                       "wording of that goal")
    elif items:
        out.append(f"kind=goal verb={verb}: 'goals' belongs to set, add and change")
    if verb == "drop" and not str(obj.get("quote") or "").strip():
        out.append("kind=goal verb=drop requires 'quote' — the person's own words, written after "
                   "the goal was set, that withdraw it")
    if verb == "check" and (not isinstance(obj.get("evidence"), str)
                            or not obj["evidence"].strip()):
        out.append("kind=goal verb=check requires 'evidence' (text) — what shows it is met")
    return out


def _person(loop) -> tuple[list[dict], list[str]]:
    """The transcript's events, and everything the person wrote to this run in order — one
    read, since grounding a numbered pick needs the events too.
    """
    ctx = loop.ctx
    opening = str(loop.instruction or "") if runkind.is_conversation(ctx) else ""
    events = goals.transcript_events(ctx.run_dir)
    return events, personwords.person_texts(events, opening=opening, brief=ctx.brief)


def _heard_later(loop, goal: dict, quote: str) -> int | None:
    """Where the person wrote `quote` after the words this goal came from, or None. For a CARRIED
    goal an answer an EARLIER run received counts too, and leaves the goal's `heard` as it was:
    that answer is in no transcript this run can read, yet it may be what withdraws the goal.
    """
    at = personwords.heard_at(quote, _person(loop)[1], after=goal["heard"])
    if at is None and goal["heard"] == goals.CARRIED:
        earlier = answered_texts(loop.ctx.routine.dir, since=str(goal.get("since") or ""))
        if personwords.heard_at(quote, earlier) is not None:
            return goals.CARRIED
    return at


def answered_texts(routine_dir: Path, *, since: str = "") -> list[str]:
    """Every settled answer this routine's runs received, oldest first, from the day `since`
    (YYYY-MM-DD) on: an answer from before a goal was taken on cannot be why it changed.
    """
    out = []
    for row in reversed(questions.answered_questions(routine_dir)):     # it lists newest first
        text = str(row.get("answer") or "").strip()
        day = str(row.get("answered_ts") or "")[:10]
        if text and (not since or not day or day >= since):
            out.append(text)
    return out


def _obs(loop, verb: str, message: str, **extra) -> dict:
    ledger = [dict(g) for g in loop.ctx.goals]
    return {"kind": "goal", "verb": verb,
            "message": f"{message}\nGOALS NOW:\n{goals.listing(ledger)}",
            "ledger": ledger, **extra}


def _refuse(verb: str, reason: str) -> dict:
    return {"kind": "goal", "verb": verb, "rejected": True, "reason": reason}


def _items(action: dict) -> list[tuple[str, str]]:
    return [(str(i.get("text") or "").strip(), str(i.get("quote") or "").strip())
            for i in action.get("goals") or [] if isinstance(i, dict)]


def _not_found(quote: str, goal: dict | None = None) -> str:
    """Why `quote` grounds nothing — for a new goal, or for a change to the existing `goal`."""
    where = ("in anything the person wrote AFTER the words this goal came from — an earlier "
             "sentence cannot be the reason a later request changed" if goal else
             "in anything the person wrote to this run")
    # naming every surface searched tells a missing quote from an unread store
    searched = (" Both this run's transcript and the answers this routine has already "
                "received (questions/answered/) were searched."
                if goal and goal["heard"] == goals.CARRIED else "")
    return (f"the words {quote!r} are not {where}.{searched} Quote them verbatim (an excerpt "
            "is fine; join two excerpts with …). A goal is theirs: when they asked for nothing "
            "like it, it belongs in your plan, not here.")


def _open(loop, verb: str, gid: str) -> dict:
    """The open goal `gid`, or the refusal saying why there is none — told apart by the
    refusal's own `rejected` key.
    """
    goal = goals.find(loop.ctx.goals, gid)
    if goal is None:
        return _refuse(verb, f"no goal {gid!r} (goal verb=list shows them)")
    if goal["status"] != "open":
        return _refuse(verb, f"{gid} is already {goal['status']} — a new request is a new goal "
                             "(verb=add)")
    return goal


def _add(loop, action: dict, verb: str) -> dict:
    ctx = loop.ctx
    if verb == "set" and (still := goals.open_goals(ctx.goals)):
        return _refuse(verb, f"goals are already open ({', '.join(g['id'] for g in still)}) — "
                             "set opens the list; add, change or drop them instead")
    items = _items(action)
    if len(goals.open_goals(ctx.goals)) + len(items) > goals.MAX_OPEN:
        return _refuse(verb, f"at most {goals.MAX_OPEN} goals open at once — merge them into "
                             "fewer end states; the steps toward them belong in your plan")
    events, texts = _person(loop)
    heard = []
    for _text, quote in items:
        if (at := personwords.heard_at(quote, texts)) is not None:
            heard.append((quote, at))
            continue
        # a bare numbered pick is grounded by, and recorded as, the WORDS of its choice
        chosen = personwords.quoted_choice(quote, events)
        at = personwords.heard_at(chosen, texts) if chosen else None
        if at is None:
            return _refuse(verb, _not_found(quote))
        heard.append((chosen, at))
    added = []
    for (text, _asked), (quote, at) in zip(items, heard, strict=True):
        goal = goals.blank(goals.next_id(ctx.goals), text, quote, source="person", heard=at,
                           turn=ctx.turn)
        ctx.goals.append(goal)
        added.append(goal["id"])
    ctx.write_status()
    return _obs(loop, verb, f"added {', '.join(added)}.")


def _change(loop, action: dict) -> dict:
    goal = _open(loop, "change", str(action.get("id") or ""))
    if goal.get("rejected"):
        return goal
    text, quote = _items(action)[0]
    at = _heard_later(loop, goal, quote)
    if at is None:
        return _refuse("change", _not_found(quote, goal))
    goal.update(text=text[:goals.TEXT_MAX], quote=quote[:goals.QUOTE_MAX], heard=at,
                turn=loop.ctx.turn, remains="")
    loop.ctx.write_status()
    return _obs(loop, "change", f"{goal['id']} now reads as the person last put it.")


def _drop(loop, action: dict) -> dict:
    goal = _open(loop, "drop", str(action.get("id") or ""))
    if goal.get("rejected"):
        return goal
    quote = str(action.get("quote") or "").strip()
    if _heard_later(loop, goal, quote) is None:
        return _refuse("drop", _not_found(quote, goal))
    goal.update(status="dropped", dropped_by=quote[:goals.QUOTE_MAX], turn=loop.ctx.turn)
    loop.ctx.write_status()
    return _obs(loop, "drop", f"{goal['id']} dropped on the person's word.")


def _check(loop, action: dict) -> dict:
    gid = str(action.get("id") or "")
    goal = _open(loop, "check", gid)
    if goal.get("rejected"):
        return goal
    evidence = str(action.get("evidence") or "").strip()
    objections = verifier.refuted(loop, [{"id": gid, "text": goal["text"], "stage": ""}],
                                  f"(checking off goal {gid} mid-run) {evidence}")
    if objections and gid not in loop._challenged:
        loop._challenged.add(gid)
        loop.ctx.claims_challenged += 1
        return _obs(loop, "check",
                    f"{gid} stays OPEN — a check of your own transcript does not support it: "
                    f"{objections[0]['evidence']}\nDo the missing work and check it again, or — "
                    "if the check is wrong, which it can be, since it reads only the tail of "
                    "your transcript — check it again with the SAME evidence and point at it. "
                    "You will not be asked twice: a repeated check stands, and the disagreement "
                    "is recorded for the person.", claims_unsupported=[gid])
    goal.update(status="met", evidence=evidence[:goals.TEXT_MAX], turn=loop.ctx.turn,
                disputed=objections[0]["evidence"] if objections else "")
    loop.ctx.claims_disputed += bool(objections)
    loop.ctx.write_status()
    return _obs(loop, "check", f"{gid} met." + (" The check's objection is recorded beside "
                                                "your evidence." if objections else ""))


def _list(loop, _action: dict) -> dict:
    return _obs(loop, "list", f"{len(loop.ctx.goals)} goal(s) this run.")


def handle_goal(loop, action: dict) -> dict:
    """The `goal` action's effect and observation."""
    verb = str(action.get("verb") or "")
    if loop.ctx.depth > 0:
        return _refuse(verb, "a child run has no goals of its own — your parent's brief is "
                             "your task")
    if verb in ("set", "add"):
        return _add(loop, action, verb)
    return {"change": _change, "drop": _drop, "check": _check, "list": _list}[verb](loop, action)


def format_goal(obs: dict, kind: str) -> str | None:
    """The observation wording for `goal` — the handler wrote the whole message."""
    if kind != "goal":
        return None
    return f"OBSERVATION (goal {obs.get('verb')}): {obs.get('message', '')}"
