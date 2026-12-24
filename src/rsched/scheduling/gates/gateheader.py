"""Can a routine's `scripts/admit.py` be PREPARED at all — asked before a fire needs the answer.

`daemon/gate_prepare.prepare_script` asks this at fire time, where the only answer it can give
is to fail the fire: an admission gate that cannot be prepared ends the run before turn 0
(`terminal(run, "failed")`), and the routine loses that fire.

Nothing asked it any earlier, and the fire is a bad place to find out. A built-in admission
reason — a pending inbox, a waiting answer, a changed stage — is read BEFORE the script, so a
header the gate rejects can sit unreached for as long as one of those keeps applying, and
surfaces only on the fire where none does. `rsched validate`, whose charter is "is the config
on THIS instance well-formed, coherent and FLYABLE?", could not see it at all.

So the question lives here, apart from the fire that needs it, and both doors ask it: admission
raises on the first problem (preparation has nothing to report to), and `validate` prints them
all. Keeping one implementation is what makes the second answer trustworthy — a checker that
drifted from the gate it predicts would tell an operator his routine is flyable because the copy
disagrees.

What is NOT here: the secrets a gate declares (resolved against the routine's grants and the
live store, `gate_prepare._injectable`) and its dependency venv (`scriptenv`). Both need more
than the file, and both already fail loudly at the fire with their own sentences.
"""

from __future__ import annotations

from pathlib import Path

from rsched.execution import scripts
from rsched.utils import utils_header

#: The gate predicate's script name — `daemon/gate_prepare.ADMIT`, named here too so a
#: read-only checker never pulls the daemon in behind it.
ADMIT = "admit"

#: A gate predicate is read whole into the preparation child, so its size is bounded there.
MAX_SOURCE_BYTES = 262144


def header_problems(routine_dir: Path, libraries_home: Path) -> list[str]:
    """Every reason `prepare_script` would refuse this routine's gate; [] = none.

    The sentences are the ones admission raises, verbatim, so an operator reading `validate`
    and an operator reading a dead fire's `gate-stderr.txt` are told the same thing.
    """
    root = Path(routine_dir)
    try:
        path = scripts.script_path(root, ADMIT).resolve(strict=True)
    except OSError:
        return ["scripts/admit.py is missing — a `script` check has no predicate to run"]
    if not path.is_relative_to(root / "scripts") or not path.is_file():
        return ["scripts/admit.py must be a contained regular file"]
    if path.stat().st_size > MAX_SOURCE_BYTES:
        return ["gate source exceeds 256 KiB"]
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"scripts/admit.py cannot be read: {exc}"]

    header = utils_header.parse_header(text)
    doc_lines = [line.strip().lower() for line in header["doc"].splitlines()]
    problems: list[str] = []
    fs_lines = [line for line in doc_lines if line.startswith("fs:")]
    if len(fs_lines) > 1:
        problems.append("duplicate gate fs declaration")
    elif fs_lines:
        _, _, bad = utils_header.parse_fs(header["fs"])
        if bad:
            problems.append("invalid gate filesystem declaration: " + "; ".join(bad))
    if header["calls"] or any(line.startswith("calls:") for line in doc_lines):
        problems.append("calls: is not supported for admission gates")
    if scripts.misdeclared(root, ADMIT) or scripts.call_problems(root, ADMIT, libraries_home):
        problems.append("misdeclared gate metadata or util calls")
    if header["net"] not in ("", "none", "outbound"):
        problems.append("invalid gate net declaration")
    return problems


def asks_a_script(cfg: object) -> bool:
    """Does this routine's enabled gate ask a `script` check — the one kind this file governs?

    Read off the config rather than the directory: a routine with a leftover `scripts/admit.py`
    and no `script` check never prepares it, so its header is not a defect in anything.
    """
    gate = getattr(cfg, "run_gate", None)
    if gate is None or not getattr(gate, "enabled", False):
        return False
    return any(str(getattr(check, "kind", "")
                   or (check.get("kind") if isinstance(check, dict) else "")) == "script"
               for check in (getattr(gate, "checks", None) or []))
