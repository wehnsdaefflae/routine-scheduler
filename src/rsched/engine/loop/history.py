"""Facts derived from a run's TRANSCRIPT — what a resumed leg rebuilds from the record rather
than from a live loop.

`replay_messages` turns the events back into the message list the model read, through the SAME
renderers the live path used, so a resumed prefix is byte-identical and stays a provider cache
hit. The rest recover what a fresh RunContext would otherwise forget: children that died with
the process, earlier legs' spend, counters and windows, the paths a run has seen, the answers
an earlier leg consumed. Where a transcript may be CUT is `runs/rewind.py`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from rsched.core.paths import resolve_rel
from rsched.endpoints.usage import fold_usage
from rsched.engine.context import contractnote
from rsched.engine.context.compaction import turn_record
from rsched.engine.observations.render import format_observation, tails_of
from rsched.messages import channels

from . import enginenote


def replay_messages(events: list[dict]) -> tuple[list[dict], int, list[dict]]:
    """Rebuild the message list from a run's transcript events: `(messages, last_turn,
    turn_records)`; the caller prepends the freshly composed system message.

    Every turn is replayed — compaction events are ignored, and the window is re-compacted on
    the next turn if it is too big. Two live feeds have no 1:1 event: child-exit ANNOUNCEMENTS
    are reconstituted from `child_end` events (flushed where the live message sat — before the
    next assistant turn; a child whose summary rode a `wait` observation is not re-announced),
    and blocking-ask answers are NOT replayed from `answer` events — the answer text already
    lives inside the ask_user observation.
    """
    # start-up cost: feeds pulls in the action router, and read models import this module
    from .feeds import child_finished_message, command_message

    messages: list[dict] = []
    records: list[dict] = []
    last_turn = 0
    # child_end events whose announcement has not been placed yet: n → payload
    pending_children: dict[int, dict] = {}
    # a slash command's text, waiting for the observation it was recorded apart from: live it
    # is ONE message (command_message), so the replay has to put the pair back together
    pending_command: str | None = None

    def flush_children() -> None:
        messages.extend({"role": "user", "content": child_finished_message(
            mode=str(p.get("mode") or "parallel"), n=int(p.get("n") or 0),
            label=str(p.get("label") or ""), workflow=str(p.get("workflow") or ""),
            status=str(p.get("status") or "?"), turns=int(p.get("turns") or 0),
            summary=str(p.get("summary") or ""),
            collected=tuple(p.get("collected") or ()))} for p in pending_children.values())
        pending_children.clear()

    for ev in events:
        kind_ev = ev.get("type")
        p = ev.get("payload") or {}
        if kind_ev == "assistant_action":
            flush_children()   # live, announcements precede the model's next action
            messages.append({"role": "assistant", "content": json.dumps(p, ensure_ascii=False)})
            turn = ev.get("turn")
            if isinstance(turn, int):
                last_turn = turn
                records.append(turn_record(turn, p))
        elif kind_ev == "observation":
            if p.get("kind") == "wait":
                # a child listed in this wait's finished rows was delivered BY it —
                # replaying an announcement on top would double its summary
                for row in p.get("finished") or []:
                    if isinstance(row, dict) and isinstance(row.get("n"), int):
                        pending_children.pop(row["n"], None)
            if p.get("user_command"):
                messages.append({"role": "user",
                                 "content": command_message(pending_command or "", p)})
                pending_command = None
                continue
            if p.get("media"):
                # the replay rebuilds TEXT-only messages, so the media is not re-attached:
                # say so instead of replaying "attached below for you to see" over nothing
                p = {k: v for k, v in p.items() if k != "media"} | {"media_replayed": True}
            # …plus whatever RODE that message, recorded verbatim live
            messages.append({"role": "user",
                             "content": format_observation(p) + tails_of(p)})
        elif kind_ev == "user_injection":
            if p.get("command"):
                pending_command = str(p.get("text", ""))
                continue
            if p.get("source") == "engine":
                # an ENGINE NOTE, not the user: replay it as the note, never as a user message
                if p.get("replay") is False:
                    continue        # boot re-authors this note on every leg; see enginenote
                messages.append({"role": "user",
                                 "content": enginenote.message(str(p.get("text", "")))})
                continue
            messages.append({"role": "user", "content": channels.injected_message(
                str(p.get("text", "")), report=bool(p.get("report")),
                via=str(p.get("via") or ""))})
        elif kind_ev == "child_end":
            n = p.get("n")
            if isinstance(n, int):
                pending_children[n] = p
        elif kind_ev == "finish":
            # the run concluded knowing (or not needing) these — never re-announce after
            pending_children.clear()
        # header / question / answer / compaction / error / child_start stay out of the prompt
    flush_children()   # a crash between _collect and the next turn still delivers the result
    contractnote.keep_last(messages)
    return messages, last_turn, records


def unaccepted_replies(events: list[dict]) -> list[dict]:
    """The replies the leg before this one sent on its LAST turn and had refused, oldest first
    — `[{raw, message}]` — when it ended because none was accepted; `[]` otherwise.

    They are the schema `error` events standing directly before the transcript's last finish:
    a turn that recovers is followed by its `assistant_action`, so only a turn that spent every
    attempt leaves them there. `replay_messages` keeps errors out of the prompt, so without
    this a resumed leg is told it was interrupted and shown nothing of what stopped it.
    """
    fin = next((i for i in range(len(events) - 1, -1, -1)
                if events[i].get("type") == "finish"), None)
    if fin is None or (events[fin].get("payload") or {}).get("authored"):
        return []
    out: list[dict] = []
    for ev in reversed(events[:fin]):
        p = ev.get("payload") or {}
        if ev.get("type") == "user_injection" and p.get("source") == "engine":
            continue            # a note the engine posted between two attempts
        if ev.get("type") != "error":
            break
        if p.get("where") == "schema" and p.get("raw"):
            out.append({"raw": str(p["raw"]), "message": str(p.get("message") or "")})
    return out[::-1]


def consumed_answers(events: list[dict]) -> list[dict]:
    """The DEFERRED answers an earlier leg of this run already consumed — `[{qid, question,
    answer}]`, in the order they arrived — for a resumed leg's digest.

    A deferred answer reaches the model exactly once: boot consumes the answer file, records
    the `answer` event, and that leg's digest renders the words. Neither half survives a later
    leg — the file is gone and `replay_messages` keeps `answer` events out of the prompt — so
    without this the words would be on the transcript and in no prompt, which reads to the run
    like an answer that never came.

    Only the BOOT-consumed kind is recovered (`source: "deferred"`); a pair carries its text
    and nothing else, because the verdicts that ride a live answer are not in the event.
    """
    out: list[dict] = []
    for ev in events:
        if ev.get("type") != "answer":
            continue
        p = ev.get("payload") or {}
        if p.get("source") != "deferred" or not str(p.get("text") or ""):
            continue
        out.append({"qid": str(p.get("qid") or ""), "question": str(p.get("question") or "?"),
                    "answer": str(p["text"])})
    return out


def orphaned_children(events: list[dict]) -> list[dict]:
    """Children that were RUNNING when the run was interrupted — a `child_start` with no
    matching `child_end` — as `[{n, label, mode, workflow}]`.

    Children are threads in the parent process, so they do NOT survive a restart: the engine
    marks them aborted and tells the model, instead of leaving it to `wait` forever.
    """
    started: dict[int, dict] = {}
    ended: set[int] = set()
    for ev in events:
        p = ev.get("payload") or {}
        n = p.get("n")
        if not isinstance(n, int):
            continue
        if ev.get("type") == "child_start":
            started[n] = {"n": n, "label": p.get("label"), "mode": p.get("mode", "parallel"),
                          "workflow": p.get("workflow", "")}
        elif ev.get("type") == "child_end":
            ended.add(n)
    return [info for n, info in started.items() if n not in ended]


def prior_usage(events: Iterable[dict]) -> dict:
    """Token spend recorded across ALL prior legs of a run's transcript — the resume base,
    since a resume starts a fresh budget window.

    Sums every event that carries usage: assistant actions, compaction calls, and the exit of
    every CHILD RUN an earlier leg collected (a child's spend is folded live at collection, so
    omitting `child_end` would understate a resumed tree).
    """
    total: dict = {"in": 0, "out": 0}
    for ev in events:
        etype = ev.get("type")
        if etype == "assistant_action":
            u = ev.get("usage")
        # The two RETIRED kinds booked their spend in the observation payload: a leg that
        # recorded one still counts — prior usage must not shrink because the kind is gone.
        elif ((etype == "observation"
               and (ev.get("payload") or {}).get("kind") in ("llm", "decide"))
              or etype in ("compaction", "child_end")):
            u = (ev.get("payload") or {}).get("usage")
        else:
            continue
        if not isinstance(u, dict):
            continue
        fold_usage(total, u)
    return total


def rehydrate_seen_paths(ctx, events: list[dict]) -> None:
    """Rebuild `write_file`'s grounding set on RESUME — the paths earlier legs read stay
    overwritable, and deletable, after an interruption.

    A root revoked between legs simply drops out of the set (`resolve_rel` raises).
    """
    roots = [*ctx.routine.fs_read_roots, *ctx.routine.fs_write_roots]
    for rel in seen_paths(events):
        try:
            ctx.seen_paths.add(str(resolve_rel(ctx.routine.dir, rel, roots)))
        except (OSError, PermissionError):
            continue


def seen_paths(events: list[dict]) -> list[str]:
    """Path strings (as the actions gave them) that earlier legs read, viewed, or wrote —
    successful read_file / view_image / write_file / edit_file observations, plus a
    read_file refusal that carries `size` (a binary file, or one over the read cap): that
    is a STAT the run has seen, and read._read_one grounds it live.
    """
    out: list[str] = []
    for ev in events:
        if ev.get("type") != "observation":
            continue
        p = ev.get("payload") or {}
        kind = p.get("kind")
        if kind in ("read_file", "view_image"):
            entries = p.get("files") or ([p] if p.get("path") else [])
            out.extend(str(f["path"]) for f in entries
                       if f.get("path") and (not f.get("error") or "size" in f))
        elif kind in ("write_file", "edit_file") and p.get("path") and not p.get("error"):
            out.append(str(p["path"]))
    return out


# Cumulative per-run telemetry counters mirrored to status.json and the finish/usage record,
# reseeded on resume so a leg does not reset them to its own tally (as usage_base does tokens).
_RESUME_COUNTER_FIELDS = ("asks_deferred", "schema_retries", "schema_forcefails", "referrals",
                          "claims_challenged", "claims_disputed", "holds", "interventions",
                          "refusal_level", "takeover_left")


def prior_counters(status: dict) -> dict:
    """Cumulative telemetry counters to reseed onto the RunContext on RESUME, read from the
    prior leg's status.json (the run dir is reused across legs). Returns {RunContext
    attribute: value}; malformed fields are skipped, util cells are deep-copied.
    """
    out: dict = {}
    utils = status.get("utils")
    if isinstance(utils, dict):
        cells = {k: dict(v) for k, v in utils.items() if isinstance(v, dict)}
        if cells:
            out["util_stats"] = cells
    # not a counter, same problem: a resumed leg must still know which reports it owes replies
    owed = status.get("reports_open")
    if isinstance(owed, list):
        out["reports_open"] = [str(r) for r in owed]
    # …and the stages ENTERED are the run's, not the leg's (else earlier work reads as skipped)
    stages = status.get("stages")
    entered = stages.get("entered") if isinstance(stages, dict) else None
    if isinstance(entered, list):
        out["phases_entered"] = [str(s) for s in entered]
    for fld in _RESUME_COUNTER_FIELDS:
        val = status.get(fld)
        if isinstance(val, int) and not isinstance(val, bool):
            out[fld] = val
    if legs := prior_legs(status):
        out["prior_legs"] = legs
    return out


#: How many prior legs' windows status.json keeps: a resume chain is bounded at three windows
#: (`budgets/ledger.TOTAL_TURN_MULTIPLE`), plus the one that re-armed it.
MAX_PRIOR_LEGS = 4


def prior_legs(status: dict) -> list[dict]:
    """The windows of every leg BEFORE the one about to boot, oldest first.

    A leg's own `write_status` replaces the whole `budgets` block, so without this the window a
    previous leg ran under (e.g. a task leg before a 12-turn revise leg) is lost. Each leg's
    block is appended as it is displaced; nothing is back-filled.
    """
    block = status.get("budgets")
    if not isinstance(block, dict):
        return []
    kept = [leg for leg in block.get("legs", []) if isinstance(leg, dict)]
    window = {k: block.get(k) for k in ("base_turn", "window_turns", "max_turns",
                                        "max_total_turns", "total_turns", "turns_left")}
    if all(v is None for v in window.values()):
        return kept[-MAX_PRIOR_LEGS:]
    if isinstance(measured := block.get("finished_window"), dict):
        window["finished_window"] = dict(measured)
    return [*kept, window][-MAX_PRIOR_LEGS:]
