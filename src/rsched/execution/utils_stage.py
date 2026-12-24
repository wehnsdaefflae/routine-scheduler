"""STAGING a util candidate: its `--selftest` runs out of the live path, and `utils/<name>` is
written only on green — so no caller ever reaches untested code, and a failure has nothing to
restore.

The candidate is a real util under a throwaway slug INSIDE the live library, because what a
selftest is entitled to (sibling calls through `gu`, its own declared needs, the jail's
private-store subtraction) is keyed on library home and util name. Staged names are hidden from
discovery. A selftest that calls its own name reaches the INSTALLED version, not the candidate.
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from rsched.git import libgit
from rsched.sandbox import sandbox
from rsched.utils import library

from . import utils_run

log = logging.getLogger("rsched.execution.utils_stage")

#: How long a staging dir may live before a later transaction removes it as crash residue —
#: far longer than a live transaction (prewarm, selftest, commit) can hold one.
STALE_AFTER_S = 3600


def staging_name(name: str) -> str:
    """The throwaway slug this attempt stages its candidate for `name` under: the util's own
    name, so residue says what it was, plus the pid and a random token, so no two attempts
    collide — two in one process included.
    """
    return f"{library.STAGING_PREFIX}{name}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def sweep_stale(home: Path, *, now: float | None = None) -> list[str]:
    """Remove staging dirs older than `STALE_AFTER_S` — what a process killed mid-transaction
    left — and return their names. Age-bounded, so a running transaction is never swept.
    """
    cutoff = (now if now is not None else time.time()) - STALE_AFTER_S
    try:
        stale = [d.name for d in (home / "utils").iterdir()
                 if d.is_dir() and d.name.startswith(library.STAGING_PREFIX)
                 and d.stat().st_mtime <= cutoff]
    except OSError:
        return []
    for staged in stale:
        library.remove_util_file(home, staged)
    if stale:
        log.warning("swept %d stale util staging dir(s): %s", len(stale), ", ".join(stale))
    return stale


def write_selftested(home: Path, name: str, content: str, *, policy: sandbox.SandboxPolicy,
                     message: str, routines_home: Path | None,
                     aborted: Callable[[], bool] | None = None) -> tuple[bool, str]:
    """Selftest `content` as a candidate for util `name`, and install and commit it only on
    green — the one transaction every util author goes through. Returns the selftest's
    `(ok, output)`; on failure `utils/<name>` is untouched.
    """
    sweep_stale(home)
    staged = staging_name(name)
    try:
        library.write_util_file(home, staged, content)
        ok, output = utils_run.selftest(home, staged, policy=policy, aborted=aborted)
    finally:
        # The one exit every path shares, an exception included: the library was never changed.
        library.remove_util_file(home, staged)
    # A traceback names the staged dir; the author is shown the util they wrote.
    output = output.replace(staged, name)
    if not ok:
        return False, output
    library.write_util_file(home, name, content)
    libgit.commit(home, message, routines_home=routines_home, paths=[f"utils/{name}"])
    return True, output
