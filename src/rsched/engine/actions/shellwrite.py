"""Which shell commands WROTE, and the record that says one did.

Every write protection lives in the FILE-action gate, which a `bash -c` redirect never calls.
Nothing here refuses — the mechanism is ACCOUNTABILITY: a command that wrote carries an
`ungated_write` marker on its observation and files ONE `ungated_write` health event per run.

What a shell line WILL write is undecidable, and seven rounds of pattern-narrowing on the
command's text never converged — the share of rows that named a read ended higher than it
began. What a command DID write is not undecidable: the engine already owns the jail, so the
writable trees are known paths — the granted roots AND the routine's own directory, where the
file-action gate does its most particular refusing. They are walked before the command and
after it, and the row is filed for what the difference names.

Two bounds this observation has, both deliberate:

* It sees those trees, not the host. A command may also write to jail scratch
  (`/tmp`, `/var/tmp`) or — with the jail off — anywhere else it can reach, and no row is
  filed. Scratch that no grant covers is nothing for an audit to open a run over; a write
  outside every granted root with the jail off is a real blind spot, and the jail is what
  closes it.
* A root that cannot be walked within the entry cap and `SCAN_S` degrades that command's marker to
  CONSERVATIVE ("may have written") rather than being silently skipped. The bound on TIME is what
  keeps a granted folder on a network mount from holding the run: there one listing can take
  longer than the command, and a mount that is gone never answers.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.health import log as health_log
from rsched.health import stream as health_stream

if TYPE_CHECKING:                                  # pragma: no cover - typing only
    from rsched.engine.loop.run_context import RunContext
    from rsched.sandbox.sandbox import SandboxPolicy

#: Entries the walk of one root may stat before it gives up and says so: far above any ordinary
#: root, since a command pays two walks.
ENTRY_CAP = 200_000

#: Seconds the walk of one root may hold a command. A large local git repository takes about one.
SCAN_S = 3.0

#: The roots that did not fit the bounds. Each is given up for the rest of the process, which is
#: one leg of one run: every further command would pay the same seconds for the same answer.
_GIVEN_UP: set[Path] = set()

#: How many changed paths the health row names before it counts the rest.
NAMED = 3


class Snapshot:
    """What each granted write root held at one moment; None for a root not seen whole."""

    __slots__ = ("trees",)

    def __init__(self, trees: dict[Path, dict[str, tuple[int, int]] | None]) -> None:
        self.trees = trees


def scan(policy: SandboxPolicy, skip: Path | None = None) -> Snapshot:
    """The writable trees as they are now: every path under them with its mtime and size.

    `skip` is the ONE subtree left out — the run's own directory. Two reasons, and both are
    about saying something true. The engine writes that run's own record (`transcript.jsonl`,
    `status.json`) on every turn, and a `shell` call may be BACKGROUNDED, so those writes land
    between this command's two scans and would be read as its own. And a write there is not
    ungated to begin with: the file actions refuse nothing in the run's own directory, so no
    gate was walked past.

    Symlinks are not followed: a link's own mtime changes when the link is rewritten, and
    following one would walk a tree no grant covers.
    """
    return Snapshot({root: _tree(root, skip) for root in _roots(policy)})


def _roots(policy: SandboxPolicy) -> list[Path]:
    """Every tree a shell command of this run may write: the grants AND the routine's own
    directory.

    The own directory belongs in the walk, not outside it. It is where the file-action gate
    does its most particular refusing — `routine.yaml`, the recipe, the memory seal, the run
    records — and a `bash -c` redirect is precisely what walks past that gate. A scan that
    skipped it would answer "nothing was written" for the writes the signal exists to name.

    Nested roots are dropped so a path under two of them is walked once.
    """
    roots = list(policy.write_roots)
    if policy.own_dir is not None:
        roots.append(policy.own_dir)
    kept: list[Path] = []
    for root in sorted(set(roots), key=lambda p: len(p.parts)):
        if not any(parent == kept_root for kept_root in kept for parent in root.parents):
            kept.append(root)
    return kept


def _tree(root: Path, skip: Path | None) -> dict[str, tuple[int, int]] | None:
    """What `root` holds, or None when it does not fit the bounds. The walk has a thread of its own
    because a clock read between two entries does not end a listing that never answers; an
    abandoned walk ends at the first answer it gets.
    """
    if root in _GIVEN_UP:
        return None
    entries: dict[str, tuple[int, int]] = {}
    whole = threading.Event()
    deadline = time.monotonic() + SCAN_S

    def work() -> None:
        if _walk(root, entries, skip, deadline):
            whole.set()

    walker = threading.Thread(target=work, name=f"shellwrite-{root.name}", daemon=True)
    walker.start()
    walker.join(SCAN_S)
    if whole.is_set():
        return entries
    _GIVEN_UP.add(root)
    return None


def _walk(root: Path, entries: dict[str, tuple[int, int]], skip: Path | None,
          deadline: float) -> bool:
    """Fill `entries` from `root`; False if a bound was reached before the walk ended.

    An unreadable directory is skipped rather than raised: the scan is accounting, and a
    permission error inside a granted root must not cost the run its turn.
    """
    stack = [root]
    while stack:
        current = stack.pop()
        if skip is not None and current == skip:
            continue
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if len(entries) >= ENTRY_CAP or time.monotonic() >= deadline:
                        return False
                    try:
                        stat = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    entries[entry.path] = (stat.st_mtime_ns, stat.st_size)
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
        except OSError:
            continue
    return True


def changed_paths(before: Snapshot, after: Snapshot) -> list[str]:
    """Every path the command added, removed or rewrote, sorted, in the roots BOTH scans saw whole:
    two part-walks of one root stop at different places, and the difference is not a write.

    A rewrite is a changed (mtime, size) pair. Two writes within one filesystem timestamp tick
    that leave the size equal are invisible to it.
    """
    changed: set[str] = set()
    for root, old in before.trees.items():
        new = after.trees.get(root)
        if old is not None and new is not None:
            changed |= {name for name in old.keys() | new.keys() if old.get(name) != new.get(name)}
    return sorted(changed)


def unseen(before: Snapshot, after: Snapshot) -> list[str]:
    """The roots the comparison can say nothing about, sorted."""
    return sorted(str(root) for root, old in before.trees.items()
                  if old is None or after.trees.get(root) is None)


def wrote(before: Snapshot, after: Snapshot) -> bool:
    """Whether this command wrote inside the granted roots, or the scan cannot say it did not."""
    return bool(changed_paths(before, after) or unseen(before, after))


def _detail(turn: int, command: str, paths: list[str], blind: list[str]) -> str:
    """The health row's words: what was written, bounded, and which roots the scan did not see."""
    if not paths:
        return (f"turn {turn}: shell command whose writable roots were too large or too slow to "
                f"walk ({', '.join(blind)}), so whether it wrote is unknown — {command[:200]}")
    named = ", ".join(paths[:NAMED])
    rest = f" and {len(paths) - NAMED} more" if len(paths) > NAMED else ""
    unsure = f" (too large or too slow to walk: {', '.join(blind)})" if blind else ""
    return (f"turn {turn}: shell command wrote past every file-action gate{unsure} — "
            f"wrote {named}{rest} — {command[:200]}")


def already_filed(routines_home: Path, run_id: str) -> bool:
    """Whether this RUN already has its `ungated_write` row on the stream.

    The latch is read back out of the stream (memoized), not held in memory, so a resumed leg
    — a new process — does not file the row again. Fails OPEN: trouble reading the stream files
    the event rather than silencing it.
    """
    if not run_id:
        return False
    try:
        return any(rec.get("event") == "ungated_write" and rec.get("run_id") == run_id
                   for rec in reversed(health_stream.health_records(Path(routines_home))))
    except Exception:  # fails open: an unreadable stream files the event
        return False


def record_ungated_write(ctx: RunContext, command: str, before: Snapshot,
                         after: Snapshot) -> None:
    """File the run's `ungated_write` health event, once per run: an audit needs WHICH RUN to
    open, and the per-call detail is already in that run's transcript.

    Best-effort: `log_health_event` swallows its own I/O errors, so a stream that cannot be
    written costs an audit row and never a turn.
    """
    home = Path(ctx.server.routines_home)
    run_id = ctx.run_id
    if already_filed(home, run_id):
        return
    health_log.log_health_event(
        home, "ungated_write",
        routine=ctx.routine.slug, run_id=run_id,
        detail=_detail(ctx.turn, command, changed_paths(before, after), unseen(before, after)),
        turn=ctx.turn or None)
