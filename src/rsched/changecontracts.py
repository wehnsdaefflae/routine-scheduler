"""The `expect` CONTRACT a change declares about ITSELF — its proposer's falsifiable claim, written
beside the change and BEFORE the evidence exists: `{change, component, targets, direction, runs,
rollback}`, appended to the changed routine's own `state/changes.jsonl`. This module writes and
validates; `measures/changes/contracts.py` scores.

A TARGET names a signature from a vocabulary that already exists, so no contract can aim at
something no run records: `friction:<signature>` (`measures.frictions.SIGNATURE`),
`health:<event>` (`health.vocab.EVENTS`) or `signal:<name>` (`measures.changes.signals.SIGNALS`).
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl
from rsched.measures.changes.signals import BY_NAME
from rsched.measures.frictions import SIGNATURE

from .health import vocab

#: The routine-level file, under its own `state/` dir.
CONTRACT_FILE = "changes.jsonl"
#: The fields a contract declares. `ts` is added by the writer — the scorer splits a routine's
#: runs at it, so the moment the claim was made is part of the record rather than of its prose.
FIELDS = ("change", "component", "targets", "direction", "runs", "rollback")
#: Which way the TARGETED reading is expected to move — of the raw reading, never of "better":
#: a signal already carries its own direction of good (`Signal.better`), and a proposer claiming
#: a rise in `cache_share` and one claiming a fall in `unmet` are both saying "the number I aimed
#: at moved the way I said".
DIRECTIONS = ("down", "up")
TARGET_KINDS = ("friction", "health", "signal")
#: A ledger item id a contract may say it closes (`items:`): a finding, a decision or a report
#: row. Stored with the contract so a closed item whose signature is later read still present
#: is `recurred` without a join through a release row.
ITEM_ID = re.compile(r"[FDR][0-9]+")
#: The run counts a contract may ask for. Below two there is no before/after to read at all; the
#: ceiling is the change family's reading window (`signals.WINDOW`) times four — a claim that
#: needs more runs than a routine gets in a month is a claim nobody will ever score.
MIN_WAIT = 2
MAX_WAIT = 20


def contract_path(routine_dir: str | Path) -> Path:
    """`<routine_dir>/state/changes.jsonl` — the ONE place a contract is written or read."""
    return Path(routine_dir) / "state" / CONTRACT_FILE


def target_problem(target: object) -> str:
    """Why `target` names no signature any run records, or `""` when it names one."""
    raw = str(target or "")
    kind, _, name = raw.partition(":")
    if kind not in TARGET_KINDS:
        return f"target {raw!r}: kind must be one of {', '.join(TARGET_KINDS)}"
    if not name:
        return f"target {raw!r}: nothing named after {kind!r}"
    if kind == "friction" and not SIGNATURE.fullmatch(name):
        return f"target {raw!r}: {name!r} is no friction signature (measures/frictions.py)"
    if kind == "health" and name not in vocab.EVENTS:
        return f"target {raw!r}: {name!r} is no health event (health.vocab.EVENTS)"
    if kind == "signal" and name not in BY_NAME:
        return f"target {raw!r}: {name!r} is no judged signal (measures/changes/signals.py)"
    return ""


def _wait_problem(wait: object) -> str:
    """Why `runs` is no run count a contract may ask for, or `""` when it is one."""
    if not isinstance(wait, int) or isinstance(wait, bool):
        return "runs must be an integer"
    if not MIN_WAIT <= wait <= MAX_WAIT:
        return f"runs must be between {MIN_WAIT} and {MAX_WAIT}, not {wait}"
    return ""


def problem(record: object) -> str:
    """Why `record` is no contract, or `""` when it is one — the ONE validator, read by the
    writer before it appends and by the scorer before it scores.

    It refuses rather than guesses, and coerces nothing: a contract nothing can read would score
    `underexposed` for ever, indistinguishable from an honest claim still waiting for its runs.
    """
    if not isinstance(record, dict):
        return "a contract is a JSON object"
    if missing := [k for k in FIELDS if k not in record]:
        return f"missing {', '.join(missing)}"
    for key in ("change", "component", "rollback"):
        if not isinstance(record[key], str) or not record[key].strip():
            return f"{key} must be a non-empty string"
    targets = record["targets"]
    if not isinstance(targets, list) or not targets:
        return "targets must be a non-empty list of signatures"
    for target in targets:
        if bad := target_problem(target):
            return bad
    if record["direction"] not in DIRECTIONS:
        return f"direction {record['direction']!r} must be one of {', '.join(DIRECTIONS)}"
    items = record.get("items", [])
    if not isinstance(items, list) or not all(
            isinstance(i, str) and ITEM_ID.fullmatch(i) for i in items):
        return "items must be a list of ledger ids such as F123, D45 or R678"
    return _wait_problem(record["runs"])


def write_contract(routine_dir: str | Path, *, change: str, component: str,
                   targets: list[str], direction: str, runs: int, rollback: str,
                   items: list[str] | None = None) -> dict:
    """Append one contract to the routine's `state/changes.jsonl` and return the row written.

    Raises ValueError with `problem`'s sentence when the shape is wrong: the moment of writing
    is the only one at which a mistyped target can still be corrected by whoever meant it.
    OSError propagates: this record is the evidence the change will be judged on, so a proposer
    that could not write it must not carry on believing it did.
    """
    record = {"ts": now_iso(), "change": change, "component": component, "targets": targets,
              "direction": direction, "runs": runs, "rollback": rollback,
              **({"items": items} if items else {})}
    if bad := problem(record):
        raise ValueError(f"not a change contract: {bad}")
    append_jsonl(contract_path(routine_dir), record)
    return record
