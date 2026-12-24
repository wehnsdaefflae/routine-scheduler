"""CHECKING a decision's proof: for each answered decision whose chosen option is still owed,
run that option's predicate and write `positive` or `negative` back to the archived record.

A check that cannot run never reads as one that failed: an unknown predicate, or one that
raises, leaves the state alone. Only the `proof` map of an archived record is written, and a
record with no proof is not rewritten at all. A `positive` proof is never re-checked; a
`negative` one is, every sweep, so a decision carried out late can clear itself.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

from rsched.core.paths import atomic_write_json, read_json, read_yaml

from . import proofs, questions

log = logging.getLogger("rsched.messages.proofcheck")


class Predicate(Protocol):
    """A named, computable check over one decision record."""

    def __call__(self, record: dict, *, rdir: Path, routines_home: Path | None) -> bool: ...


def _live_config(record: dict, rdir: Path, routines_home: Path | None) -> dict:
    """The config the patch would have landed in — the target's, or the asker's own."""
    target = str(record.get("config_target") or "").strip()
    path = ((routines_home / target / "routine.yaml")
            if target and routines_home else rdir / "routine.yaml")
    try:
        loaded = read_yaml(path)
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _holds(live: object, patch: dict) -> bool:
    """Does `live` hold every key the patch names, to the value it names? Key by key: a patch
    is a partial document, and a whole-object comparison would read every applied patch as not
    applied.
    """
    if not isinstance(live, dict):
        return False
    for key, want in patch.items():
        have = live.get(key)
        if isinstance(want, dict):
            if not _holds(have, want):
                return False
        elif have != want:
            return False
    return True


def config_patch_live(record: dict, *, rdir: Path, routines_home: Path | None) -> bool:
    """Is the `config_patch` this decision proposed LIVE in the config it targets? False when
    the record carries no patch: nothing may be assumed proven.
    """
    patch = record.get("config_patch")
    if not isinstance(patch, dict) or not patch:
        return False
    return _holds(_live_config(record, rdir, routines_home), patch)


#: Predicate id → the check. A routine filing a decision chooses from this table; anything else
#: it might promise is evidence in its own state, which this instance cannot compute.
PREDICATES: dict[str, Predicate] = {"config_patch_live": config_patch_live}


def known(predicate: str) -> bool:
    """Can this instance check that predicate?"""
    return str(predicate) in PREDICATES


def run_predicate(predicate: str, record: dict, *, rdir: Path | None = None,
                  routines_home: Path | None = None) -> bool:
    """Run one predicate by id. KeyError for an unknown one — a caller asks `known` first."""
    if predicate not in PREDICATES:
        raise KeyError(f"no proof predicate {predicate!r} — this instance can check "
                       f"{sorted(PREDICATES)}")
    return PREDICATES[predicate](record, rdir=rdir or Path(), routines_home=routines_home)


def _outstanding(proof: dict) -> tuple[str, dict]:
    """The option whose proof is still owed — `in_progress` or `negative` — or ("", {})."""
    for option, entry in proof.items():
        if isinstance(entry, dict) and entry.get("state") in (proofs.IN_PROGRESS,
                                                              proofs.NEGATIVE):
            return str(option), entry
    return "", {}


def check_record(record: dict, *, rdir: Path,
                 routines_home: Path | None = None) -> dict | None:
    """That record with its proof moved on, or None when nothing moved: no proof, nothing
    outstanding, an unknown predicate, one that raised, or a state that already says so.
    """
    proof = record.get("proof")
    if not isinstance(proof, dict) or not proof:
        return None
    option, entry = _outstanding(proof)
    if not option:
        return None
    predicate = str(entry.get("predicate") or "")
    if not known(predicate):
        return None
    try:
        found = run_predicate(predicate, record, rdir=rdir, routines_home=routines_home)
    except Exception:
        # One routine's broken config must not stop the sweep over the others, and an exception
        # is no verdict.
        log.exception("proof predicate %s raised for %s", predicate, record.get("qid"))
        return None
    if entry.get("state") == (proofs.POSITIVE if found else proofs.NEGATIVE):
        return None
    return {**record, "proof": proofs.checked(proof, option, found=found)}


def sweep_routine(rdir: Path, *, routines_home: Path | None = None) -> int:
    """Check every answered decision of ONE routine; returns how many proofs moved."""
    adir = questions.archive_dir(Path(rdir))
    if not adir.is_dir():
        return 0
    moved = 0
    for path in sorted(adir.glob("*.json")):
        record = read_json(path)
        if not isinstance(record, dict) or not record.get("answered"):
            continue
        updated = check_record(record, rdir=Path(rdir), routines_home=routines_home)
        if updated is None:
            continue
        atomic_write_json(path, updated)
        moved += 1
        log.info("proof %s of %s is now %s", record.get("qid"), Path(rdir).name,
                 proofs.state_of(updated))
    return moved


def sweep_home(routines_home: Path) -> int:
    """Every routine of one home; returns how many proofs moved in total."""
    home = Path(routines_home)
    if not home.is_dir():
        return 0
    return sum(sweep_routine(d, routines_home=home)
               for d in sorted(home.iterdir()) if (d / "routine.yaml").is_file())
