"""The HAND-BACK: how a finished run's files and summary reach the run it reports to.

One implementation for every sender — a child run, a detached background task, a branched
conversation. The sender writes into its OWN `artifacts/`; `collect` copies that into the
receiver's `artifacts/from-<noun>-<key>/` and names the paths that landed, and `text` words the
message that carries them. Namespaced by the sender's key, so siblings never overwrite each other.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

log = logging.getLogger("rsched.runs.handback")

#: Where a sender writes what it is handing back: its own `artifacts/`, not a special channel.
SUBDIR = "artifacts"

#: The senders. Not the child-run modes: a background task is no mode, yet hands back the same way.
SUB = "sub"                  # a child run — keyed by the child's number
BACKGROUND = "bg"            # a detached task's delivery — keyed by the task id
BRANCH = "branch"            # a branched conversation's result — keyed by the branch slug


def dirname(noun: str, key: str | int) -> str:
    """The receiver-relative directory one sender's files land in — stable, so the receiver can
    name the path later.
    """
    return f"{SUBDIR}/from-{noun}-{key}"


def collect(src_dir: Path, parent_dir: Path, noun: str, key: str | int) -> tuple[str, ...]:
    """Copy a sender's `artifacts/` into the receiver's and return the receiver-relative paths
    that landed. Best-effort: a copy failure hands back no files, never a failed sender.

    The copy overwrites and adds (a repeated hand-back is idempotent). The answer is enumerated
    from the SOURCE and confirmed against the destination, because a slot keyed by child number
    accumulates other runs' files.
    """
    if not src_dir.is_dir() or not any(src_dir.iterdir()):
        return ()
    rel = dirname(noun, key)
    dst = parent_dir / rel
    try:
        shutil.copytree(src_dir, dst, dirs_exist_ok=True)
    except OSError as exc:
        log.warning("hand-back %s: could not collect artifacts: %s", rel, exc)
        return ()
    mine = sorted(p.relative_to(src_dir).as_posix()
                  for p in src_dir.rglob("*") if p.is_file())
    return tuple(f"{rel}/{p}" for p in mine if (dst / p).is_file())


def paths_line(paths: tuple[str, ...]) -> str:
    """How a receiver is told WHAT it was handed — "" when the sender wrote nothing."""
    if not paths:
        return ""
    return ("Collected into your artifacts/: " + ", ".join(paths)
            + " — read them from there; the sender's own dir is not in your reach.")


def text(*, headline: str, summary: str, paths: tuple[str, ...], follow_on: str) -> str:
    """The one wording of a hand-back: what finished, what it said, what it left, what to do
    with it. `headline` and `follow_on` are the caller's — the parts that differ by sender.
    """
    body = [headline, "", summary.strip() or "(no summary was written.)"]
    if line := paths_line(paths):
        body += ["", line]
    if follow_on:
        body += ["", follow_on]
    return "\n".join(body)
