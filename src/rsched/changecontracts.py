"""The `expect` CONTRACT a change declares about ITSELF — what its proposer says will move.

Every change to a routine is already judged from its own runs (measures/change_effects.py),
but only on the GENERAL signals. A change made to fix ONE thing — a Done-when line left unmet,
a health event that kept firing, an error class, one cost signal — is never checked against that
thing: its verdict reads `improved` because the run got cheaper, or `too few runs` because the
recipe moved again, and nobody learns whether the defect it was aimed at went away.

A contract is the proposer's own falsifiable claim, written BESIDE the change and BEFORE the
evidence exists: `{change, component, targets, direction, runs, rollback}` — which change, which
part of the routine it touched, the signature it expects to move, which way, how many runs on
the changed key it wants before anyone judges it, and the commit to go back to.
`measures/change_contracts.py` scores it. Writing the claim first is the whole mechanism: a
proposer that names its evidence afterwards can always find some, and
`change_frictions.aims` — the nearest thing that existed before — has to INFER the aim from an
`Addresses:` line in a commit message, which only a proposer with a git commit can leave and
which says nothing about how many runs the claim needs.

A TARGET names a signature from a vocabulary that ALREADY exists, so no contract can aim at
something no run records:

- `friction:<signature>` — a per-run failure signature (measures/frictions.py): `edit_miss`,
  `script:<name>`, `refused:<kind>`, and `unmet:d<n>` for a Done-when line. Spelled by the ONE
  regex that already reads them out of an `Addresses:` line
  (`readmodels/change_frictions.SIGNATURE`), so a contract and the moment test can never
  disagree about what counts as a signature;
- `health:<event>` — a health-event kind (health_vocab.EVENTS);
- `signal:<name>` — one of the judged signals (measures/change_signals.py `SIGNALS`).

A contract may also name the ledger ITEMS its change closes (`items: ["F123", …]`), so a
finding's signature is a stored fact rather than a join through a release row: a closed item
whose contract later reads the signature still present is `recurred`
(`readmodels/items/item_recurrence.py`, docs/items.md).

`problem` is the one validator, and it REFUSES rather than guesses. A target outside those three
vocabularies is a typo its writer must see at the moment of writing, because a contract nothing
can read scores `underexposed` for ever — indistinguishable from an honest claim still waiting
for its runs, which is the one failure mode that would quietly empty this whole layer.

This module WRITES; nothing here reads a verdict. The file is the routine's own
`state/changes.jsonl`, appended through the single JSONL writer (`paths.append_jsonl`): a
contract predicts the behaviour of ONE routine and belongs in that routine's state, not with the
proposer that wrote it — several proposers change the same routine, and a reader asking "what was
promised about this routine?" must not have to know which of them to ask.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl
from rsched.measures.change_frictions import SIGNATURE
from rsched.measures.change_signals import SIGNALS

from .health import health_vocab

#: The routine-level file, under its own `state/` dir.
CONTRACT_FILE = "changes.jsonl"
#: The fields a contract declares. `ts` is added by the writer — the scorer splits a routine's
#: runs at it, so the moment the claim was made is part of the record rather than of its prose.
FIELDS = ("change", "component", "targets", "direction", "runs", "rollback")
#: Which way the TARGETED reading is expected to move — of the raw reading, never of "better":
#: a signal already carries its own direction of good (`change_signals.Signal.better`), and a
#: proposer claiming a rise in `cache_share` and one claiming a fall in `unmet` are both saying
#: "the number I aimed at moved the way I said".
DIRECTIONS = ("down", "up")
TARGET_KINDS = ("friction", "health", "signal")
#: A ledger item id a contract may say it closes: a finding, a decision or a report row.
ITEM_ID = re.compile(r"[FDR][0-9]+")
#: The run counts a contract may ask for. Below two there is no before/after to read at all; the
#: ceiling is the fleet's own reading window (`change_fleet.WINDOW`) times four — a claim that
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
    if kind == "health" and name not in health_vocab.EVENTS:
        return f"target {raw!r}: {name!r} is no health event (health_vocab.EVENTS)"
    if kind == "signal" and name not in {s.name for s in SIGNALS}:
        return f"target {raw!r}: {name!r} is no judged signal (measures/change_signals.py)"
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

    Nothing is coerced. A run count that arrived as `"3"` and a target that arrived as a bare
    string instead of a list are both a caller bug, and a writer that quietly fixed them would
    make the stored shape depend on which caller wrote the row.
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

    Raises ValueError with `problem`'s sentence when the shape is wrong — the refusal is loud
    because the caller is a proposer in the middle of making a change, which is the only moment
    at which a mistyped target can still be corrected by whoever meant something by it.
    OSError propagates like any write: this record is the evidence the change will be judged on,
    so a proposer that could not write it must not carry on believing it did.
    """
    record = {"ts": now_iso(), "change": change, "component": component, "targets": targets,
              "direction": direction, "runs": runs, "rollback": rollback,
              **({"items": items} if items else {})}
    if bad := problem(record):
        raise ValueError(f"not a change contract: {bad}")
    append_jsonl(contract_path(routine_dir), record)
    return record
