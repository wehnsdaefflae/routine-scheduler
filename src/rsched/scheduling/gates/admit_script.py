"""A routine's own gate predicate, `scripts/admit.py` (the `script` check): its name, and
whether its header lets it be prepared at all.

Admission asks at fire time, where the first problem fails the preparation; `rsched validate`
asks ahead of any fire and prints them all. Both read this ONE implementation, in the same
sentences, so a routine called flyable is one admission will really prepare. Not judged here:
the secrets the predicate declares and its dependency venv, which need more than the file and
fail at the fire with their own sentences.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from rsched.execution import scripts
from rsched.utils.header import parse_fs, parse_header

if TYPE_CHECKING:
    from rsched.config import RoutineConfig

#: The predicate's script name. Not `gate`: routines run a `scripts/gate.py` of their own as an
#: in-run check runner, which admission must never mistake for its predicate.
ADMIT = "admit"

#: A gate predicate is read whole into the preparation child, so its size is bounded.
MAX_SOURCE_BYTES = 262144


def header_problems(routine_dir: Path, libraries_home: Path) -> list[str]:
    """Every reason preparation would refuse this routine's `scripts/admit.py`; [] = none."""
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

    header = parse_header(text)
    doc_lines = [line.strip().lower() for line in header["doc"].splitlines()]
    problems: list[str] = []
    fs_lines = [line for line in doc_lines if line.startswith("fs:")]
    if len(fs_lines) > 1:
        problems.append("duplicate gate fs declaration")
    elif fs_lines:
        _, _, bad = parse_fs(header["fs"])
        if bad:
            problems.append("invalid gate filesystem declaration: " + "; ".join(bad))
    if header["calls"] or any(line.startswith("calls:") for line in doc_lines):
        problems.append("calls: is not supported for admission gates")
    if scripts.misdeclared(root, ADMIT) or scripts.call_problems(root, ADMIT, libraries_home):
        problems.append("misdeclared gate metadata or util calls")
    if header["net"] not in ("", "none", "outbound"):
        problems.append("invalid gate net declaration")
    return problems


def asks_a_script(cfg: RoutineConfig) -> bool:
    """Does this routine's enabled gate ask a `script` check?

    Read off the config, not the directory: a leftover `scripts/admit.py` under a gate that
    asks no `script` check is prepared by nothing, so its header is no defect.
    """
    gate = cfg.run_gate
    if gate is None or not gate.enabled:
        return False
    return any(check.get("kind") == "script" for check in gate.checks)
