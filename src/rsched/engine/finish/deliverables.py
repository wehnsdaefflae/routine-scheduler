"""WHAT A RUN PRODUCED, collected by the engine at the close-out — never declared by the model.

So a run can neither over-claim its output nor forget it. `collect` returns `[{path, size,
kind}]` from three passes: files modified since the run started under the routine's
DELIVERABLE DIRS (an mtime reading, so a util's or a script's file counts), the run dir's own
new files minus the engine's records, and every path the run's file actions wrote — the only
pass that reaches outside the routine's folder. It cannot see a util writing outside those two
trees, a file written and then removed, or one copied in with its old mtime.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rsched.core.paths import within
from rsched.engine.prompt import promptcapture
from rsched.runs import brief
from rsched.runs.fileactivity import file_activity

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

#: Where a deliverable lives, under the routine's own folder (the same three dirs the console's
#: artifact panel serves, named here because the engine must not import the web package).
DELIVERABLE_DIRS = ("artifacts", "reports", "output")

#: Path segments that hold INTERMEDIATES, never deliverables: a pipeline builds in `build/` and
#: copies the finished file up. A dot-segment goes the same way (caches, VCS internals).
SKIP_SEGMENTS = frozenset({"build", "__pycache__", "node_modules"})

#: The RUN DIR's own engine-written records — the run's bookkeeping, not its product: every
#: file the engine or the daemon writes under a run dir, so none reads as something the run
#: produced. A name owned by a constant is IMPORTED rather than spelled again, because a copied
#: string drifts silently.
RUN_DIR_RECORDS = frozenset({
    "transcript.jsonl", "transcript.jsonl.gz", "status.json", "result.md",
    "control.json", "control-applied.json", "gate.json", "gate-stderr.txt",
    "sigkill-retry.json", "notes.md",
    promptcapture.FILE, brief.FILE,
})
#: Run-dir subtrees that are the harness talking to itself (a util's spilled stdout, archived
#: context). `sub` too: a child's deliverables reach the parent by being COPIED into its
#: `artifacts/`, where pass 1 already finds them.
RUN_DIR_SKIP_DIRS = frozenset({"outputs", "history", "sub", "consumed", ".util_outputs"})

#: `kind` vocabulary, and the order the rows come back in — what the run was ASKED to produce
#: first, the odd ones last.
ARTIFACT, HANDBACK, RUN_FILE, OUTSIDE = "artifact", "handback", "run-file", "outside"
_RANK = {ARTIFACT: 0, HANDBACK: 1, RUN_FILE: 2, OUTSIDE: 3}

#: The one run whose collection is in hand. The close-out collects ONCE and two writers read it
#: (the `result.md` footer and the `status.json` key `status_snapshot` adds), so the scan
#: happens once per run and an ordinary turn's status write does no filesystem walk at all.
#: One entry, replaced wholesale: keeping a map would grow forever in a long-lived process.
_COLLECTED: dict[str, list[dict]] = {}


def _started_epoch(ctx: RunContext) -> float:
    """The run's start as a POSIX timestamp — the floor an mtime is compared against.

    Read from the run's own timestamp, which is UTC and is also what the registry and the gate
    parse. A resumed leg keeps the original stamp, so a resume collects what the whole run
    produced rather than only this leg's share.
    """
    try:
        return datetime.strptime(ctx.run_ts, "%Y%m%d-%H%M%S").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return 0.0


def _is_deliverable(rel: Path) -> bool:
    """False for anything under an intermediates directory (or a dot-dir)."""
    return not any(part in SKIP_SEGMENTS or part.startswith(".") for part in rel.parts[1:])


def _row(path: str, size: int, kind: str) -> dict[str, Any]:
    return {"path": path, "size": size, "kind": kind}


def _new_files(tree: Path, since: float) -> list[tuple[Path, int]]:
    """(file, size) for everything under `tree` modified at or after `since`.

    Best-effort per file: a path that vanishes mid-walk, or one the process may not stat, is
    skipped rather than failing a close-out that has already done its work.
    """
    out: list[tuple[Path, int]] = []
    if not tree.is_dir():
        return out
    for p in tree.rglob("*"):
        try:
            st = p.stat()
        except OSError:
            continue
        if p.is_file() and st.st_mtime >= since:
            out.append((p, st.st_size))
    return out


def _deliverable_dirs(base: Path, since: float) -> list[dict]:
    """Pass 1 — what changed under the run's own deliverable dirs, whoever wrote it."""
    rows: list[dict] = []
    for sub in DELIVERABLE_DIRS:
        for p, size in _new_files(base / sub, since):
            rel = p.relative_to(base)
            if not _is_deliverable(rel):
                continue
            name = rel.as_posix()
            rows.append(_row(name, size,
                             HANDBACK if name.startswith(f"{sub}/from-") else ARTIFACT))
    return rows


def _run_dir_files(run_dir: Path, base: Path, since: float) -> list[dict]:
    """Pass 2 — new files in the run's own dir that are not the engine's own records."""
    rows: list[dict] = []
    for p, size in _new_files(run_dir, since):
        rel = p.relative_to(run_dir)
        if rel.parts[0] in RUN_DIR_SKIP_DIRS or rel.name in RUN_DIR_RECORDS:
            continue
        if not _is_deliverable(Path("_") / rel):
            continue
        rows.append(_row(p.relative_to(base).as_posix(), size, RUN_FILE))
    return rows


def _written_paths(run_dir: Path) -> list[tuple[str, list[str]]]:
    """(path, bases) for every path the run's FILE ACTIONS wrote or edited, in first-touched
    order — the transcript's own account, children included.
    """
    return [(str(row.get("path") or ""), list(row.get("bases") or []))
            for row in file_activity(run_dir)
            if (row.get("writes") or row.get("edits")) and row.get("path")]


def _resolve(path: str, run_dir: Path, base: Path, bases: list[str]) -> Path | None:
    """The file a recorded path NAMES, or None when nothing at it exists now.

    A relative path means nothing without the dir of the run that touched it, which is why the
    read model records the bases per row: a child's working-dir file lives under `sub/<n>/`, and
    resolving it against the parent alone makes it a row that points at nothing.
    """
    rel = Path(path)
    if rel.is_absolute():
        return rel if rel.is_file() else None
    for cand in [run_dir / b / rel for b in bases if b] + [run_dir / rel, base / rel]:
        if cand.is_file():
            return cand
    return None


def _action_writes(run_dir: Path, base: Path, since: float, seen: set[str]) -> list[dict]:
    """Pass 3 — the file actions' own writes, and the only pass that reaches outside the tree.

    A path already found by pass 1 or 2 is skipped (`seen`), so a write into `artifacts/` is one
    row and keeps the kind that says what it is.
    """
    rows: list[dict] = []
    for path, bases in _written_paths(run_dir):
        resolved = _resolve(path, run_dir, base, bases)
        if resolved is None:
            continue
        inside = within(base, resolved)
        name = resolved.relative_to(base).as_posix() if inside else str(resolved)
        if name in seen:
            continue
        try:
            size = resolved.stat().st_size
        except OSError:
            continue
        if inside and resolved.stat().st_mtime < since:
            continue
        seen.add(name)
        rows.append(_row(name, size, RUN_FILE if inside else OUTSIDE))
    return rows


def collect(ctx: RunContext) -> list[dict]:
    """Everything this run produced: `[{path, size, kind}]`, deliverables first.

    Called ONCE, by the close-out, before `result.md` is written — the footer and the
    `status.json` key are then the same reading. A subrun collects nothing: it reports through
    its parent's transcript and its files reach the parent as a hand-back.
    """
    if ctx.depth > 0:
        return []
    base, run_dir, since = ctx.routine.dir, ctx.run_dir, _started_epoch(ctx)
    rows = _deliverable_dirs(base, since) + _run_dir_files(run_dir, base, since)
    seen = {row["path"] for row in rows}
    rows += _action_writes(run_dir, base, since, seen)
    rows.sort(key=lambda r: (_RANK.get(r["kind"], 9), r["path"]))
    _COLLECTED.clear()
    _COLLECTED[str(run_dir)] = rows
    return rows


def recorded(ctx: RunContext) -> list[dict]:
    """What `collect` found for THIS run, or nothing — the read-only view for `status.json`.

    A live run's status write gets `[]` and so writes no key at all: the list exists once the
    run has ended, which is the only moment the question "what did it produce" has an answer.
    """
    return _COLLECTED.get(str(ctx.run_dir), [])


def human_size(size: int) -> str:
    """A byte count as a reader reads it — the footer's and the rail's shared wording."""
    if size < 1024:
        return f"{size} B"
    scaled = float(size)
    for unit in ("KB", "MB", "GB"):
        scaled /= 1024.0
        if scaled < 1024 or unit == "GB":
            return f"{scaled:.1f} {unit}"
    return f"{scaled:.1f} GB"


def footer(rows: list[dict]) -> str:
    """The `result.md` footer — "" when the run produced nothing, so nothing is appended.

    A row outside the routine's own folder SAYS so: that is the one fact about a deliverable a
    reader cannot recover from its path alone.
    """
    if not rows:
        return ""
    lines = ["", "## Deliverables", ""]
    for row in rows:
        note = " · written outside its own folder" if row["kind"] == OUTSIDE else ""
        lines.append(f"- `{row['path']}` — {human_size(row['size'])}{note}")
    return "\n".join(lines) + "\n"
