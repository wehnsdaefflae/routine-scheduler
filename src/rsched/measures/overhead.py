"""How much of a run went to its TASK and how much to its own PROCESS — a deterministic reading
of the run's landed actions and their observations, the same for a live run and a kept transcript.

Every landed action is FRICTION (a turn the harness took: a hold, an error, a failed tool call,
a rejected reply, a chain element not executed), PROCESS (the run working on itself: notebook,
rules, goals, jobs, recipe, records), BY_RULE (what the engine or the recipe requires of it) or
TASK — everything else.

FRICTION is judged by a call's OUTCOME, not by its exit code: a non-zero exit the callee
DECLARED informational (`informational-exits:`, stamped onto the observation by
`engine/observations/outcome.py`) is a call that did what it was asked, so it is not charged.
Without that, a routine whose own tooling answers in exit codes — a gate armed with `--detach`,
a poll that says "still running" — reads as harness friction every time it succeeds, while the
armings that really died read identically. The share must separate those two.

An action the engine PERFORMED for a rule is BY_RULE and in no count: no
turn went to it, and the counts are of what the run did. `process_share` is (process + friction)
/ all, read against a fleet bar CALIBRATED on hand-classified runs: never move it, or a rule here,
without re-running that.
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from rsched.runs.transcript import is_hold, is_informational_exit, is_performed

from .frictions import in_task, recorded_events
from .overhead_reading import BY_RULE, FRICTION, PROCESS, TASK

#: Kinds that ARE the run working on its own process, whatever they name: its notebook, the
#: general rules that bind it, the goals it keeps, the jobs it opens and checkpoints.
PROCESS_KINDS = frozenset({"memory_read", "memory_write", "read_rule", "goal", "job"})
#: Kinds whose targets decide: a file action on the routine's own process artefacts is process.
FILE_KINDS = frozenset({"read_file", "view_image", "write_file", "edit_file", "delete", "move",
                        "mkdir"})
#: Kinds whose ARGUMENTS decide, conservatively: every path they name must be a process
#: artefact, and at least one must be named, or the call is the task's.
CALL_KINDS = frozenset({"shell", "script", "util"})

#: Files that are a recipe or its config — the routine's own, or a JOB's inside its workspace.
_RECIPE_FILES = frozenset({"main.md", "tuning.yaml", "routine.yaml"})
#: Directories that hold nothing but process: a recipe's stages (the routine's or a job's) and
#: its notebook, at any depth of the own dir.
_PROCESS_ANYWHERE = frozenset({"stages", ".memory"})
#: Directories directly under the routine's own dir that hold nothing but its process — except
#: the CURRENT run's children under `runs/<ts>/sub/` (`_bucket`).
_PROCESS_DIRS = frozenset({"inbox", "questions", "runs", ".util_outputs", ".jobs"})
#: Engine- and recipe-owned process files in a `state/` dir — everything else there is product.
_PROCESS_STATE = frozenset({"phase.json", "plan.md", "notes.md", "obligations.json",
                            "finish-line.json", "reminders.json"})
#: Words that NAME a record of the process — matched as whole WORDS of a path component or
#: program name (`mail-log.jsonl`, `reviewLedger`), never as a substring ("journalhub" is a
#: product). `log` takes no plural: a `logs/` folder is usually a product's.
_RECORD_WORDS = frozenset({"ledger", "backlog", "journal", "worklog", "changelog", "tracker",
                           "log"})
#: Outside the own dir a CHANGELOG is a project's product and a "tracker" a product's name; a
#: ledger, backlog, journal or worklog there is still the run's own record of its work.
_OUTSIDE_WORDS = frozenset({"ledger", "backlog", "journal", "worklog"})
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
#: A child's delivered work, landed in the parent's `artifacts/` (runs/handback.dirname).
_HANDBACK = re.compile(r"^from-(sub|bg|branch)-")
#: A token that looks like a path: it has a slash or ends in a data/document/code file
#: extension, and is not a flag or a URL. The extension list is closed on purpose — a shell
#: heredoc's `json.load` or `d.get` is code, not a path.
_PATHISH = re.compile(r"^[^-]\S*(/\S*|\.(md|json|jsonl|ya?ml|toml|txt|csv|tsv|py|sh|html?|log|out"
                      r"|js|css|php|xml|ini|cfg|db|sqlite|gz))$", re.IGNORECASE)
_SPLIT = re.compile(r"[;&|<>()`$\"'=,]+")


def _relative(path: str, routine_dir: str) -> str | None:
    """`path` relative to the routine's own dir, or None when it lies outside it. A relative
    path is the run's own (it resolves in the routine dir, or in a job's workspace there).
    """
    p = str(path).strip()
    if not p:
        return None
    if not p.startswith(("/", "~")):
        return str(PurePosixPath(p))
    root = routine_dir.rstrip("/")
    if p.rstrip("/") == root:   # the own dir NAMED, as `cd <dir> &&` names it
        return "."
    return str(PurePosixPath(p[len(root) + 1:])) if p.startswith(root + "/") else None


def is_record_name(name: str, words: frozenset[str] = _RECORD_WORDS) -> bool:
    """Does a path component or program name carry a record WORD — `ledger`, `mail-log`,
    `reviewLedger`, `WORKLOG.md` — whole, a plural `s` allowed except on `log`?
    """
    tokens = {w.lower() for w in _WORD.findall(name)}
    return bool(words & (tokens | {t[:-1] for t in tokens if t.endswith("s") and t != "logs"}))


def is_process_path(path: str, routine_dir: str) -> bool:
    """Is `path` one of the routine's own PROCESS artefacts (its recipe, notebook, phase, plan,
    notes, inbox, past runs, or a file named as a ledger/backlog/journal)?
    """
    rel = _relative(path, routine_dir)
    if rel is None:     # outside the own dir: only a file or folder NAMED as a run's record
        return any(is_record_name(part, _OUTSIDE_WORDS) for part in PurePosixPath(path).parts[-2:])
    if rel in (".", ""):
        return False
    parts = PurePosixPath(rel).parts
    if (rel == "scripts/outcome.py" or parts[0] in _PROCESS_DIRS or parts[-1] in _RECIPE_FILES
            or _PROCESS_ANYWHERE.intersection(parts)):
        return True
    if parts[-2:-1] == ("state",) and parts[-1] in _PROCESS_STATE:
        return True
    return any(is_record_name(part) for part in parts)


def _bucket(path: str, routine_dir: str, run_ts: str) -> str:
    """PROCESS or TASK for one named path. A child's work is the task's delegated product,
    whatever it is called: under this run's own `runs/<run_ts>/sub/`, or handed back into
    `artifacts/from-…` (runs/handback.dirname).
    """
    rel = _relative(path, routine_dir)
    parts = PurePosixPath(rel).parts if rel is not None else ()
    if ((parts[:1] == ("artifacts",) and len(parts) > 1 and _HANDBACK.match(parts[1]))
            or (run_ts and parts[:3] == ("runs", run_ts, "sub"))):
        return TASK
    return PROCESS if is_process_path(path, routine_dir) else TASK


def _in_state(path: str, routine_dir: str) -> bool:
    """Is `path` under the routine's own `state/` dir?"""
    rel = _relative(path, routine_dir)
    return rel is not None and PurePosixPath(rel).parts[:1] == ("state",)


def _file_targets(action: dict) -> list[str]:
    """The paths a file action names: its `paths`, else whichever of `path`/`src`/`dest` it has."""
    paths = action.get("paths")
    if isinstance(paths, list) and paths:
        return [str(p) for p in paths if p]
    return [str(action[f]) for f in ("path", "src", "dest") if action.get(f)]


def _is_stage_read(action: dict, routine_dir: str) -> bool:
    """A read of the run's OWN stage module (or `main.md`) — the recipe ORDERING the read.

    A recipe that says "read the stage module for the stage you are on" makes that read part of
    following the instruction, not bookkeeping a revision could remove.
    """
    for target in _file_targets(action):
        rel = _relative(target, routine_dir)
        if rel is None:
            return False
        parts = PurePosixPath(rel).parts
        if not (parts and (parts[0] == "stages" or parts[-1] == "main.md")):
            return False
    return bool(_file_targets(action))


#: A leading `cd <dir> &&` says where the command RUNS, which is not one of the things it is
#: about: counted as an operand, the identical one-liner would score `task` with the prefix and
#: `process` without it. It is not noise either — every RELATIVE path after it resolves THERE —
#: so it is the BASE for those tokens rather than dropped: `cd <another routine> && cat
#: state/plan.md` stays the task's work.
_LEADING_CD = re.compile(r"^\s*cd\s+('[^']*'|\"[^\"]*\"|\S+)\s*&&\s*")


def _call_tokens(action: dict) -> list[str]:
    """The path-like tokens a shell command, script or util call names."""
    kind = action.get("kind")
    base = ""
    if kind == "shell":
        text = str(action.get("command") or "")
        if (lead := _LEADING_CD.match(text)) is not None:
            base = lead.group(1).strip("'\"")
            text = text[lead.end():]
    else:
        text = " ".join(str(a) for a in (action.get("args") or []))
    try:
        words = shlex.split(text, posix=True)
    except ValueError:
        words = text.split()
    tokens: list[str] = []
    for word in words:
        tokens.extend(t for t in _SPLIT.split(word) if t)
    found = [t for t in tokens if _PATHISH.match(t) and "://" not in t]
    if not base:
        return found
    # relative tokens resolve in the `cd` target, absolute ones speak for themselves
    return [t if t.startswith("/") else str(PurePosixPath(base) / t) for t in found]


def _call_is_process(action: dict, routine_dir: str, run_ts: str) -> bool:
    """Is this shell, script or util call the run working on its own process? Conservative: it
    must name at least one path, and what it names decides.
    """
    name = str(action.get("name") or "")
    if (action.get("kind") == "script" and name == "outcome") or is_record_name(name):
        return True
    named = [t for t in _call_tokens(action) if _relative(t, routine_dir) not in (".", "")]
    if not named:
        return False
    # a script or util handed a record-keeping PROGRAM first (`bin/ledger.py add …`) is keeping
    # that record, whatever else it names; otherwise every path it names must be the process's
    if action.get("kind") != "shell" and is_record_name(PurePosixPath(named[0]).name):
        return True
    if action.get("kind") == "shell":
        # the ONE-OFF action over nothing but the routine's own state: the run hand-keeping its
        # records field by field, not doing its task (a script over the same files is tooling)
        return all(_bucket(t, routine_dir, run_ts) == PROCESS or _in_state(t, routine_dir)
                   for t in named)
    return all(_bucket(t, routine_dir, run_ts) == PROCESS for t in named)


def classify(action: dict, obs: dict | None, routine_dir: str, run_ts: str = "") -> str:
    """One landed action, with the observation it came back with: TASK, PROCESS or FRICTION.

    FRICTION first, whatever the action was aimed at. `run_ts` names the run whose children's
    work under `runs/<run_ts>/sub/` is its task's.
    """
    kind = str(action.get("kind") or "")
    performed = obs is not None and is_performed(obs)   # its failure is not the run's friction
    if obs is not None and not performed and (is_hold(obs) or obs.get("rejected")
                                              or obs.get("error")):
        return FRICTION
    exit_code = obs.get("exit") if obs is not None and not performed else None
    if (kind in ("script", "util") and isinstance(exit_code, int) and exit_code != 0
            and not (obs is not None and is_informational_exit(obs))):
        # a tool call that FAILED (a shell's non-zero is grep saying "no match"). An exit the
        # callee DECLARED informational is not one: the call did what it was asked, and charging
        # it would read a routine's own successful tooling as harness friction.
        return FRICTION
    # BY RULE, before the process buckets: the engine requires a finish of every run, and a
    # recipe naming its own stage modules requires the read that loads one; a rule had the engine
    # perform the rest.
    if performed or kind == "finish" or (kind == "script" and action.get("name") == "outcome"):
        return BY_RULE
    if kind == "read_file" and _is_stage_read(action, routine_dir):
        return BY_RULE
    if kind in PROCESS_KINDS:
        return PROCESS
    if kind in FILE_KINDS:
        targets = _file_targets(action)
        process = bool(targets) and all(_bucket(t, routine_dir, run_ts) == PROCESS for t in targets)
        return PROCESS if process else TASK
    if kind in CALL_KINDS:
        return PROCESS if _call_is_process(action, routine_dir, run_ts) else TASK
    return TASK


def from_events(events: Iterable[dict], routine_dir: str | Path) -> dict | None:
    """The run's three counts and its `process_share` — the share of its counted actions that
    were NOT its task — or None when it landed no action at all.
    """
    root = str(routine_dir)
    counts = {TASK: 0, PROCESS: 0, FRICTION: 0, BY_RULE: 0}
    run_ts = ""
    pending: dict | None = None
    for ev in in_task(events):
        if ev.get("type") == "header" and ev.get("run_id"):
            run_ts = str(ev["run_id"]).rpartition(":")[2]
        payload = ev.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = ev.get("type")
        if kind == "assistant_action":
            if pending is not None:
                counts[classify(pending, None, root, run_ts)] += 1
            pending = payload
        elif kind == "observation" and not is_performed(payload):
            if pending is not None:
                counts[classify(pending, payload, root, run_ts)] += 1
                pending = None
            # a chain element the engine never ran is a turn's worth of writing lost
            not_run = payload.get("not_executed")
            counts[FRICTION] += len(not_run) if isinstance(not_run, list) else 0
        elif kind == "error" and payload.get("where") == "schema":
            counts[FRICTION] += 1
    if pending is not None:
        counts[classify(pending, None, root, run_ts)] += 1
    total = sum(counts.values())
    if not total:
        return None
    # `by_rule` is counted (denominator) and not charged (numerator) — the numerator is what a
    # recipe revision could remove.
    return {**counts,
            "process_share": round((counts[PROCESS] + counts[FRICTION]) / total, 3)}


def of_run(run_dir: Path, routine_dir: str | Path) -> dict | None:
    """One run's overhead from its transcript (plain or rotated `.gz`), or None when there is
    no transcript or no action in it — UNKNOWN, never a zero share.
    """
    events = recorded_events(run_dir)
    return None if events is None else from_events(events, routine_dir)
