"""One-shot boot migration: answers a recipe-revision leg consumed come back as HELD decisions.

MIGRATION(expires=2027-02-15) — delete this module, its boot call and its test once the record
below exists on the instance.

THE CAUSE, fixed in `engine/reviseleg.consumes_answers`: the narrow revise leg drained deferred
answers at boot and at every turn boundary. Draining archives the answer, deletes the pending
record and moves the file to `consumed/`, so the card left the Decisions page as answered and
read as delivered, while the one leg that read it may only edit the recipe. No later run saw it,
and the routine went on reporting the decision as unanswered.

WHAT IT DOES: every answer event inside a revise leg (a leg whose framing note says it was
resumed for a recipe revision only) whose qid never reached a run is re-filed as a pending ask
plus a HELD answer (`answerfile.HELD`). Held, no run consumes it and no gate counts it, so a
month-old instruction never acts by itself; the card reads "no run will read this — <why>" with
`deliver` and `settle`, and the operator decides each one.

WHAT IT LEAVES ALONE, each with its reason in the record:

* an answer that later reached a run (an `answer` event for the qid in a leg that is not a
  revise leg, after the strand);
* an access-request decision — the web applied the grant when it was clicked, a forever grant
  is in the config and a this-run grant ended with its run, so the text carries nothing to do;
* a qid already in flight again (pending or queued), withdrawn, or settled by the operator;
* a routine with no `questions/answered/` archive row to rebuild the ask from.

Runs at daemon boot and records what it re-filed and skipped in
`.control/migrations/stranded-answers.json`; while that record exists it does nothing.
"""

from __future__ import annotations

import logging
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json, read_json
from rsched.messages import answerfile, withdraw
from rsched.runs.transcript import stream_events

log = logging.getLogger("rsched.daemon.migrate_stranded_answers")

RECORD = Path(".control") / "migrations" / "stranded-answers.json"

#: What consumption added to the archived ASK; the pending record is the archive without them.
ANSWER_KEYS = ("answered", "answer", "answer_source", "answered_ts", "consumed",
               "first_consumed", "revised", "decision")

#: The words the revise leg's framing note opened with in every transcript this repairs.
REVISE_NOTE = "resumed for a RECIPE REVISION only"


def _legs(transcript: Path) -> list[tuple[bool, list[dict]]]:
    """The run's legs in order, each as (is a revise leg, its events); a finish closes a leg."""
    legs: list[list[dict]] = [[]]
    for event in stream_events(transcript):
        legs[-1].append(event)
        if event.get("type") == "finish":
            legs.append([])
    return [(any(e.get("type") == "user_injection"
                 and REVISE_NOTE in str((e.get("payload") or {}).get("text") or "")
                 for e in leg), leg) for leg in legs if leg]


def _answers(routine_dir: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Per qid: the first time a revise leg took its answer, and the last time a run read one."""
    stranded: dict[str, str] = {}
    read: dict[str, str] = {}
    runs = routine_dir / "runs"
    for run_dir in sorted(runs.iterdir() if runs.is_dir() else ()):
        # the plain file, or its rotated `.gz` — `stream_events` reads whichever is there
        for revise, leg in _legs(run_dir / "transcript.jsonl"):
            for e in leg:
                qid = str((e.get("payload") or {}).get("qid") or "")
                if e.get("type") != "answer" or not qid:
                    continue
                ts = str(e.get("ts") or "")
                if revise:
                    stranded.setdefault(qid, ts)
                else:
                    read[qid] = max(read.get(qid, ""), ts)
    return stranded, read


def _skip_reason(routine_dir: Path, qid: str, at: str, read_at: str) -> str:
    """Why `qid` is left alone, or "" when it is re-filed held."""
    if read_at > at:
        return "a run read an answer to it after the strand"
    if (routine_dir / "questions" / "pending" / f"{qid}.json").is_file() \
            or answerfile.path(routine_dir, qid).is_file():
        return "it is in flight again"
    archived = read_json(routine_dir / "questions" / "answered" / f"{qid}.json")
    if not isinstance(archived, dict) or not archived.get("question"):
        return "no archived ask to rebuild it from"
    if withdraw.withdrawn(archived):
        return "the asking routine withdrew it"
    if archived.get("settled_by"):
        return "the operator settled it"
    if archived.get("request"):
        return "an access decision, applied when it was clicked"
    return ""


def refile(routine_dir: Path, qid: str, at: str) -> None:
    """Re-file `qid` as a pending ask with its archived answer HELD for the operator."""
    archived = read_json(routine_dir / "questions" / "answered" / f"{qid}.json")
    if not isinstance(archived, dict):
        return
    ask = {k: v for k, v in archived.items() if k not in ANSWER_KEYS}
    atomic_write_json(routine_dir / "questions" / "pending" / f"{qid}.json", {**ask, "qid": qid})
    answerfile.write(routine_dir, qid, {
        "text": str(archived.get("answer") or ""),
        "source": str(archived.get("answer_source") or "web"),
        "ts": str(archived.get("answered_ts") or at),
        answerfile.HELD: (f"a recipe-revision leg took this answer on {at[:10]} and no run "
                          f"ever read it — deliver it, or settle it if its moment has passed")})


def run_migration(server) -> dict | None:
    """Re-file every stranded answer under `server.routines_home` once; the record, or None."""
    home = Path(server.routines_home)
    record_path = home / RECORD
    if record_path.exists() or not home.is_dir():
        return None
    refiled: list[dict] = []
    skipped: list[dict] = []
    for routine_dir in sorted(d for d in home.iterdir()
                              if d.is_dir() and not d.name.startswith(".")):
        stranded, read = _answers(routine_dir)
        for qid, at in sorted(stranded.items()):
            row = {"routine": routine_dir.name, "qid": qid, "stranded_at": at}
            why = _skip_reason(routine_dir, qid, at, read.get(qid, ""))
            if why:
                skipped.append({**row, "why": why})
                continue
            refile(routine_dir, qid, at)
            refiled.append(row)
    record = {"ran": now_iso(), "refiled": refiled, "skipped": skipped}
    atomic_write_json(record_path, record)
    log.warning("stranded answers: %d re-filed held for the operator, %d left alone",
                len(refiled), len(skipped))
    return record
