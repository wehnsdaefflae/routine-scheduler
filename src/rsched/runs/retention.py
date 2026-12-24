"""Run RETENTION: delete the run dirs past `keep_runs` and gzip the transcripts of the older
ones kept. The one writer over a routine's `runs/` tree after the fact, and it never touches a
live run.
"""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

from .registry import ACTIVE_STATES, run_index

#: Transcripts older than this many most recent runs are gzipped.
GZIP_AFTER_RUNS = 5


def _gzip_in_place(plain: Path) -> None:
    """Compress `<name>` to `<name>.gz` and remove the plain file. Best-effort: on failure the
    plain file stays and the partial archive goes (`transcript.open_bytes` reads either).
    """
    if not plain.exists():
        return
    gz = plain.with_suffix(plain.suffix + ".gz")
    try:
        with plain.open("rb") as src, gzip.open(gz, "wb") as dst:
            shutil.copyfileobj(src, dst)
        plain.unlink()
    except OSError:
        gz.unlink(missing_ok=True)


def apply_retention(routine_dir: Path, slug: str, keep_runs: int) -> None:
    """Delete run dirs beyond `keep_runs` (oldest first) and gzip the transcript and LLM-task
    sidecar of the kept runs older than the `GZIP_AFTER_RUNS` most recent.
    """
    runs = run_index(routine_dir, slug)  # newest first
    alive = {r.ts for r in runs if r.state in ACTIVE_STATES}
    for r in runs[keep_runs:]:
        if r.ts in alive:
            continue
        shutil.rmtree(r.dir, ignore_errors=True)
    for r in runs[GZIP_AFTER_RUNS:keep_runs]:
        if r.ts in alive:
            continue
        _gzip_in_place(r.dir / "transcript.jsonl")
        _gzip_in_place(r.dir / "llm-tasks.jsonl")
        # rglob: nested child trees (sub/N/sub/M/…) compress too
        for sub in (r.dir / "sub").rglob("transcript.jsonl"):
            _gzip_in_place(sub)
