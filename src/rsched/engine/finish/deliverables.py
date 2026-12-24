"""WHAT A RUN PRODUCED, collected by the engine — never declared by the model.

A run used to NAME its output in prose, or not at all: the summary said "the report is written"
and a reader had to go looking for it. This is the engine's own answer, recorded at the close-out
(`engine/finish/loopend.py`) in `status.json` as `deliverables: [{path, size, kind}]`, as a footer
in `result.md`, and as links in the run page's rail (`static/components/rundeliverables.js`). The
split is the one the indexed archive uses: the engine decides the list, so a run cannot over-claim
it and cannot forget it.

## What it looks at, and in what order

1. The DELIVERABLE DIRS under the run's own folder (`artifacts/`, `reports/`, `output/`),
   every file whose mtime is at or after the run's start. An mtime reading, not a transcript
   one, so a file a UTIL or a SCRIPT wrote there counts exactly like one a `write_file` wrote —
   which is the whole point of collecting rather than asking. A child's hand-back lands here
   too (`engine/child.handback_dirname` copies it to `artifacts/from-<noun>-<key>/`), so it
   needs no pass of its own and is marked `handback`.
2. The RUN DIR's own new files, minus the engine's records and the util spill — a script that
   writes its output beside the transcript instead of into a deliverable dir.
3. Every path the run's FILE ACTIONS wrote, from the transcript read model
   (`runs/fileactivity.py`), which already derives writes and edits from observation
   events with the children folded in. This is the pass that reaches OUTSIDE the run's folder:
   such a row is kept and marked `outside`, because a file written outside the routine's own
   dir is a thing a reader must be told about, not a thing to hide.

## What it CANNOT see, stated rather than implied

A UTIL or a SCRIPT that writes OUTSIDE the deliverable dirs and outside the run dir — into the
routine's `state/`, or into a granted root elsewhere — leaves no observation naming the path and
is not under a tree this scans, so it does not appear. Pass 3 sees a FILE ACTION anywhere, pass 1
and 2 see any writer in two trees; a util writing to a third place is the gap. Widening pass 2 to
the whole routine dir was rejected: that tree holds every past run, and a close-out may not walk
it. A deletion is invisible too — this lists what EXISTS at the close-out, so a file the run wrote
and then removed is simply absent. Finally, mtime is the clock the filesystem kept, so a file
copied in with its old timestamp preserved reads as untouched.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.paths import within
from rsched.engine.prompt import promptcapture
from rsched.runs import brief

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

#: Where a deliverable lives, under the run's own folder (the same three dirs the console's
#: artifact panel serves, named here because the engine must not import the web package).
DELIVERABLE_DIRS = ("artifacts", "reports", "output")

#: Path segments that hold INTERMEDIATES, never deliverables: a pipeline builds in `build/` and
#: copies the finished file up. A dot-segment goes the same way (caches, VCS internals).
SKIP_SEGMENTS = frozenset({"build", "__pycache__", "node_modules"})

#: The RUN DIR's own engine-written records — the run's bookkeeping, not its product. `outputs`
#: is where a util's over-long stdout spills, and `history` where compaction archives context:
#: both are the harness talking to itself. `sub` is left out because a child's deliverables
#: reach the parent by being COPIED into its `artifacts/`, where pass 1 already finds them.
#: Enumerated from every writer of a path under a run dir, so a record the engine or the daemon
#: keeps there cannot read as something the run produced. The two whose NAME is owned by a
#: constant are IMPORTED rather than spelled again: a copied string drifts silently, and both
#: of these were missing from the first version of this set — the prompt capture is written
#: through its own module, so it does not appear in a search for `run_dir / "<name>"`, and it
#: then read as a 26 KB deliverable of every run that produced nothing at all.
RUN_DIR_RECORDS = frozenset({
    "transcript.jsonl", "transcript.jsonl.gz", "status.json", "result.md",
    "control.json", "control-applied.json", "gate.json", "gate-stderr.txt",
    "sigkill-retry.json", "notes.md",
    promptcapture.FILE, brief.FILE,
})
RUN_DIR_SKIP_DIRS = frozenset({"outputs", "history", "sub", "consumed", ".util_outputs"})

#: `kind` vocabulary, and the order the rows come back in — what the run was ASKED to produce
#: first, the odd ones last.
ARTIFACT, HANDBACK, RUN_FILE, OUTSIDE = "artifact", "handback", "run-file", "outside"
_RANK = {ARTIFACT: 0, HANDBACK: 1, RUN_FILE: 2, OUTSIDE: 3}

#: The one run whose collection is in hand. The close-out collects ONCE and two writers read it
#: (the footer `loopend` renders and the `status.json` key `status_snapshot` adds), so the scan
#: happens once per run and an ordinary turn's status write does no filesystem walk at all.
#: One entry, replaced wholesale: a run closes out once, and keeping a map would grow forever in
#: a long-lived daemon process.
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


def _row(path: str, size: int, kind: str) -> dict:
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
    from rsched.runs.fileactivity import file_activity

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

    A row outside the run's own folder SAYS so, in the words the decision asked for: that is
    the one fact about a deliverable a reader cannot recover from its path alone.
    """
    if not rows:
        return ""
    lines = ["", "## Deliverables", ""]
    for row in rows:
        note = " · written outside its own folder" if row["kind"] == OUTSIDE else ""
        lines.append(f"- `{row['path']}` — {human_size(row['size'])}{note}")
    return "\n".join(lines) + "\n"
