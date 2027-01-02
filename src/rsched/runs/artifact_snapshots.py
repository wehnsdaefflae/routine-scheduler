"""Per-reply snapshots of a conversation's `artifacts/`, so a rewind restores the files too.

A conversation is not versioned, so each reply's close-out copies `artifacts/` into
`.artifact-snapshots/<run-ts>-t<turn>/` and a rewind restores the newest snapshot taken at or
before the turn it kept. A plain tree, so it is recoverable by hand; inside the conversation,
so it travels with it; dotted, so the artifact listing never serves it. Snapshots are ordered
by run stamp and then TURN NUMBER, never by name. Best-effort: a lost undo point never fails a
reply.

A file the snapshot before holds unchanged is not copied again: the new snapshot gets one more
NAME for it, so the store costs the files that changed and not a copy of the folder per reply.
A file in `artifacts/` itself is never one of those names: a run edits it in place, and a
snapshot must not change with it.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

log = logging.getLogger("rsched.runs.artifact_snapshots")

#: Where the snapshots live, inside the conversation.
SNAP_DIR = ".artifact-snapshots"

#: How many per-reply snapshots a conversation keeps: a rewind reaches for a recent reply, and
#: an unbounded store is a silent disk problem. A `pre-restore-…` copy, which a rewind set
#: aside, leaves with the snapshot it is named for.
KEEP = 12

_PRE_RESTORE = "pre-restore-"


def _turn_of(name: str) -> int:
    """The turn a snapshot name encodes (`<run-ts>-t<turn>`), or -1 when it encodes none."""
    _, _, tail = name.rpartition("-t")
    return int(tail) if tail.isdecimal() else -1


def _age_key(snapshot: Path) -> tuple[str, int]:
    """Orders snapshots by when they were taken: `-t10` is newer than `-t9`, which names are not."""
    stamp, _, _ = snapshot.name.rpartition("-t")
    return stamp, _turn_of(snapshot.name)


def _snapshots(conv_dir: Path) -> list[Path]:
    """Every per-reply snapshot, oldest first (not the `pre-restore-…` safety copies)."""
    root = conv_dir / SNAP_DIR
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir()
                   if p.is_dir() and not p.name.startswith(_PRE_RESTORE)), key=_age_key)


def _unchanged(source: Path, twin: Path) -> bool:
    """Is `twin`, a snapshot's file, what `source` still holds? Told by size and modification
    time, which a copy keeps.
    """
    try:
        held, now = twin.lstat(), source.stat()
    except OSError:
        return False
    return held.st_size == now.st_size and held.st_mtime_ns == now.st_mtime_ns


def _copy(src: Path, dest: Path, like: Path | None) -> None:
    """Copy the tree `src` to `dest`. A file the snapshot `like` holds unchanged at the same
    place becomes one more name for that file; where the filesystem refuses, it is copied.
    """
    def place(source: str, target: str) -> str:
        if like is not None:
            twin = like / Path(source).relative_to(src)
            if _unchanged(Path(source), twin):
                try:
                    os.link(twin, target)
                except OSError:
                    pass
                else:
                    return target
        return str(shutil.copy2(source, target))

    shutil.copytree(src, dest, copy_function=place)


def _newest(conv_dir: Path, *, but: Path | None = None) -> Path | None:
    """The newest per-reply snapshot, `but` left out; None when there is none."""
    snaps = [snap for snap in _snapshots(conv_dir) if snap != but]
    return snaps[-1] if snaps else None


def take(conv_dir: Path, run_ts: str, turn: int) -> Path | None:
    """Snapshot `artifacts/` for the reply that just ended; None when there was nothing to keep.

    Re-taking the same turn overwrites its snapshot.
    """
    src = conv_dir / "artifacts"
    if not src.is_dir() or not any(src.iterdir()):
        return None            # the common case: a reply that wrote no deliverable
    dest = conv_dir / SNAP_DIR / f"{run_ts}-t{turn}"
    try:
        if dest.exists():
            shutil.rmtree(dest)
        _copy(src, dest, _newest(conv_dir, but=dest))
        prune(conv_dir)
        return dest
    except OSError as exc:
        log.warning("artifact snapshots: could not snapshot %s: %s", src, exc)
        return None


def prune(conv_dir: Path, keep: int = KEEP) -> int:
    """Drop the oldest per-reply snapshots beyond `keep`, and every set-aside copy whose
    snapshot is gone; returns how many snapshots went.
    """
    snaps = _snapshots(conv_dir)
    gone = snaps[:max(0, len(snaps) - keep)]
    kept = {snap.name for snap in snaps[len(gone):]}
    dropped = 0
    for old in gone:
        try:
            shutil.rmtree(old)
            dropped += 1
        except OSError as exc:
            log.warning("artifact snapshots: could not prune %s: %s", old, exc)
    for aside in _set_aside(conv_dir):
        if aside.name.removeprefix(_PRE_RESTORE) in kept:
            continue
        try:
            shutil.rmtree(aside)
        except OSError as exc:
            log.warning("artifact snapshots: could not prune %s: %s", aside, exc)
    return dropped


def _set_aside(conv_dir: Path) -> list[Path]:
    """Every `pre-restore-…` copy a rewind left."""
    root = conv_dir / SNAP_DIR
    if not root.is_dir():
        return []
    return [p for p in root.iterdir() if p.is_dir() and p.name.startswith(_PRE_RESTORE)]


def restore(conv_dir: Path, through_turn: int) -> dict | None:
    """Put `artifacts/` back to the newest snapshot taken at or before `through_turn`.

    Returns `{restored, from, kept}` — the snapshot's name and the name of the `pre-restore-…`
    copy the current state was set aside under — or None when no snapshot covers that turn,
    which is nothing to put back rather than a failure.
    """
    candidates = [p for p in _snapshots(conv_dir) if 0 <= _turn_of(p.name) <= through_turn]
    if not candidates:
        return None
    snap = candidates[-1]
    live = conv_dir / "artifacts"
    kept = ""
    try:
        if live.is_dir() and any(live.iterdir()):
            backup = conv_dir / SNAP_DIR / f"{_PRE_RESTORE}{snap.name}"
            if backup.exists():
                shutil.rmtree(backup)
            # what the last reply left is usually what is live, so the copy costs next to nothing
            _copy(live, backup, _newest(conv_dir))
            kept = backup.name
        if live.is_dir():
            shutil.rmtree(live)
        shutil.copytree(snap, live)     # a copy of its own: the live files are edited in place
    except OSError as exc:
        log.warning("artifact snapshots: could not restore %s: %s", snap, exc)
        return None
    return {"restored": True, "from": snap.name, "kept": kept}
