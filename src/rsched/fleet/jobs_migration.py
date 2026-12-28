"""MIGRATION(expires=2027-02-01): one-shot move of a routine's job store from `state/jobs.json` to
its own directory, `.jobs/`, which the jail and the virtual machine can seal.
"""

from __future__ import annotations

import logging
from pathlib import Path

from rsched.core.paths import read_json
from rsched.git import libgit

from . import jobs

log = logging.getLogger(__name__)

_OLD = "state/jobs.json"
_MESSAGE = f"migration: the job store moves to {jobs.JOBS_FILE}"


def _is_the_engines(path: Path) -> bool:
    """Is it a job store? A routine without jobs may keep a file of its own under that name."""
    raw = read_json(path)
    return isinstance(raw, dict) and isinstance(raw.get("jobs"), list) and "run" in raw


def migrate_stores(routines_home: Path, *others: Path) -> list[str]:
    """Move every store below the homes, commit each where it is versioned, and return the
    directories changed as `<home>/<slug>`. A store that is in the new place already stays, and the
    old file with it, for a person to compare. One that cannot be moved is logged and left.
    """
    changed = []
    for home in map(Path, (routines_home, *others)):
        for old in sorted(home.glob(f"*/{_OLD}")):
            routine, new = old.parent.parent, jobs.store_path(old.parent.parent)
            try:
                if not _is_the_engines(old):
                    continue
                if new.exists():
                    log.warning("%s was left: %s exists already", old, new)
                    continue
                new.parent.mkdir(exist_ok=True)
                old.rename(new)
            except OSError as exc:                # one bad store must not stop the boot
                log.warning("could not move the job store %s: %s", old, exc)
                continue
            tracked = libgit.git(routine, "ls-files", "--", _OLD).stdout.strip()
            libgit.commit(routine, _MESSAGE, routines_home=Path(routines_home),
                          paths=[jobs.JOBS_FILE, *([_OLD] if tracked else [])], only=True)
            changed.append(f"{home.name}/{routine.name}")
    if changed:
        log.warning("job stores moved: %s", ", ".join(changed))
    return changed
