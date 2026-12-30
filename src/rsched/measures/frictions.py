"""What went WRONG in one run, as SIGNATURES — a failure named the same way in every run of every
routine, read from the events the engine already writes; nothing here judges a turn. A signature
is counted per run, and its readers ask only whether it happened (`changes/moment.py`).

Three things are deliberately no signature, because no change to a routine can address them: a
`shell` command's non-zero exit (how `grep` says "no match"), an endpoint error or classifier
refusal (the transport failing), and a goal `b<n>` (one person's request to one run).

A fourth is no signature because nothing went wrong at all: a non-zero exit the callee DECLARED
informational (`informational-exits:`). The call answered as documented, so naming it would read
a working tool as a defect of the routine that calls it correctly.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

from rsched.runs.transcript import is_informational_exit, is_performed, stream_events

#: Every spelling a signature takes — the ONE definition a change contract's target and a recipe
#: commit's `Addresses:` line are checked against:
#:
#: - `schema` — a reply that was not a valid action (an `error` at `where: schema`);
#: - `script:<name>` / `util:<name>` — that script or util exited non-zero;
#: - `edit_miss` — an `edit_file` whose anchor was not found or not unique;
#: - `read_miss` — a `read_file` of a path that is not there;
#: - `memory_cap` — a `memory_write` refused by the note cap;
#: - `refused:<kind>` — any other error that action came back with;
#: - `deferral:<rung>` — the finish was set aside by that rung of the finish gate;
#: - `budget:<resource>` — that budget was spent and the run took its reserved finish turn;
#: - `unmet:d<n>` — the run's final accounting left that Done-when line unmet.
SIGNATURE = re.compile(r"(schema|edit_miss|read_miss|memory_cap"
                       r"|(script|util|refused|deferral|budget):[\w.\-]+|unmet:d\d+)")
#: The rung a deferral is counted under when its observation carries none of the gate's keys.
NO_RUNG = "no_action"
#: Kinds whose non-zero exit or error is not a failure of the run's harness (module docstring).
NOT_COUNTED = frozenset({"shell", "finish", "reminder_hold", "assist_hold",
                         "provenance_hold"})


def _observation(payload: dict, rungs: Sequence[str]) -> str | None:
    kind = str(payload.get("kind") or "")
    if kind == "finish" and payload.get("rejected"):
        rung = next((r for r in rungs if payload.get(r)), NO_RUNG)
        return f"deferral:{rung}"
    if kind in NOT_COUNTED:
        return None
    exit_code = payload.get("exit")
    if (kind in ("script", "util") and isinstance(exit_code, int) and exit_code != 0
            and not is_informational_exit(payload)):
        # an exit the callee DECLARED informational is the documented answer, not a failure to
        # name: a signature counted per run would otherwise read a working tool as a defect
        return f"{kind}:{payload.get('name') or '?'}"
    if not payload.get("error"):
        return None
    error = str(payload["error"])
    if kind == "edit_file" and "anchor" in error:
        return "edit_miss"
    if kind == "read_file" and "No such file" in error:
        return "read_miss"
    if kind == "memory_write" and "capped" in error:
        return "memory_cap"
    return f"refused:{kind or '?'}"


def in_task(events: Iterable[dict]) -> Iterator[dict]:
    """The events minus each REVIEW LEG's span — its opening note up to the run's finish event.
    The leg is the run looking back, not the task, and is recorded apart.
    """
    review = False
    for ev in events:
        payload = ev.get("payload")
        if ev.get("type") == "user_injection" and isinstance(payload, dict) and payload.get(
                "review_leg"):
            review = True
        elif ev.get("type") == "finish":
            review = False
        if not review:
            yield ev


def from_events(events: Iterable[dict], rungs: Sequence[str]) -> dict[str, int]:
    """Every signature in one run's events, with how often it happened.

    `rungs` is the finish gate's ladder — the key each rung records on its deferral, in the
    order the gate asks them. It is passed in so this module holds no copy of a ladder the
    engine declares: a deferral is named for the FIRST key its observation carries.
    """
    found: Counter[str] = Counter()
    unmet: list[str] = []
    for ev in in_task(events):
        payload = ev.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = ev.get("type")
        if kind == "observation":
            if is_performed(payload):     # a rule's action failing is no friction of the run's
                continue
            if sig := _observation(payload, rungs):
                found[sig] += 1
        elif kind == "error" and payload.get("where") == "schema":
            found["schema"] += 1
        elif kind == "user_injection" and payload.get("budget"):
            found[f"budget:{payload['budget']}"] += 1
        elif kind == "stopping_update":
            judged = payload.get("judged")
            if isinstance(judged, dict):     # the LAST update is the run's final accounting
                unmet = [str(i) for i, v in judged.items()
                         if v == "unmet" and str(i).startswith("d")]
    found.update(f"unmet:{i}" for i in unmet)
    return dict(sorted(found.items()))


def recorded_events(run_dir: Path) -> Iterator[dict] | None:
    """One run's transcript events, streamed from the plain file or its rotated `.gz` — or None
    when there is none that can be read: a run nobody can read is UNKNOWN, never an empty run.
    """
    path = Path(run_dir) / "transcript.jsonl"
    on_disk = path if path.exists() else path.with_suffix(".jsonl.gz")
    return stream_events(path) if os.access(on_disk, os.R_OK) else None


def of_run(run_dir: Path, rungs: Sequence[str]) -> dict[str, int] | None:
    """One run's signatures from its transcript, or None when there is no transcript to read —
    UNKNOWN, never an empty dict: a run with no record of what happened did not run cleanly.
    """
    events = recorded_events(run_dir)
    return None if events is None else from_events(events, rungs)
