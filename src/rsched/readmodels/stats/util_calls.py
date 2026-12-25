"""Per-util execution statistics: since when a util exists, when it was last revised, how often it
ran, succeeded, was mis-called or was refused, and what its isolation profile costs.

Joined from the library's git history (created, revised), the usage stream (the outcome counts
each run recorded) and retained transcripts, scanned only for the runs whose usage record carries
no counts. A transcript shows executions alone, so refusals are counted from the stream only. A
call its run's abort ended is counted nowhere: it says nothing about the util.

The Stats tab computes this live; `write_util_stats_snapshot` persists it for routines.
"""

from __future__ import annotations

import logging
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import memo
from rsched.core.ids import now_iso
from rsched.core.paths import atomic_write_json
from rsched.git import libgit
from rsched.library import reads
from rsched.runs.transcript import read_events
from rsched.runs.usage_stream import usage_runs
from rsched.sandbox import sandboxprofile
from rsched.utils import calltree
from rsched.utils.header import USAGE_ERROR_EXIT

log = logging.getLogger("rsched.util_stats")

#: What a call can come to, as `RunContext.count_util` records it: `usage_error` is a call with
#: bad arguments, `missing` one of no such util, `denied` a permission refusal and `rejected` a
#: malformed action.
OUTCOMES = ("ok", "error", "usage_error", "missing", "denied", "rejected")
_EXECUTED = ("ok", "error", "usage_error")   # outcomes where the util actually ran
_PSEUDO = ("list", "show")                   # catalog discovery, not execution

#: transcript -> (its fingerprint, its counts). Its own table, because one entry per transcript
#: would flood `memo.memoized`'s bound; each backfill prunes it to the transcripts it read.
_transcript_memo: dict[str, tuple[tuple, dict]] = {}


def _git_dates(home: Path) -> dict[str, dict]:
    """Map util name → {created, revised} (ISO committer dates) for every util that ever
    lived in the library repo; empty without git history. Memoized on the reflog, which every
    commit and pull appends to.
    """
    return memo.memoized(f"util-dates:{home}", [home / ".git" / "logs" / "HEAD"],
                         lambda: _read_git_dates(home))


def _read_git_dates(home: Path) -> dict[str, dict]:
    try:
        r = libgit.git(home, "log", "--format=%x01%cI", "--name-only", "--", "utils")
    except (OSError, subprocess.TimeoutExpired):
        return {}
    dates: dict[str, dict] = {}
    current = ""
    for line in r.stdout.splitlines():
        if line.startswith("\x01"):
            current = line[1:].strip()
            continue
        parts = line.strip().split("/")
        if len(parts) >= 2 and parts[0] == "utils" and current:  # utils/<name>/…
            name = parts[1]
            # newest commit comes first: the first sighting is the last revision,
            # every later sighting pushes `created` further into the past
            dates.setdefault(name, {"revised": current})["created"] = current
    return dates


def _merge(dst: dict, name: str, counts: dict, first: str = "", last: str = "") -> None:
    cell = dst.setdefault(name, {"counts": dict.fromkeys(OUTCOMES, 0),
                                 "first": "", "last": ""})
    for k, v in counts.items():
        if k in cell["counts"]:
            cell["counts"][k] += int(v or 0)
    if first and (not cell["first"] or first < cell["first"]):
        cell["first"] = first
    if last and last > cell["last"]:
        cell["last"] = last


def _stream_utils(server: ServerConfig) -> tuple[dict, set[str], int]:
    """(per-util aggregate, counted root run ids, counted run count) from the usage stream. A
    root id marks its whole run dir, children included, as needing no backfill.

    Read per RUN, never per leg: a resumed leg's record carries the run's cumulative counts.
    """
    agg: dict[str, dict] = {}
    covered: set[str] = set()
    counted = 0
    for rec in usage_runs(server.routines_home):
        if "utils" not in rec:
            continue
        covered.add(str(rec.get("run_id") or "").split("#")[0])
        counted += 1
        ts = str(rec.get("ts") or "")
        for name, counts in (rec.get("utils") or {}).items():
            if not isinstance(counts, dict) or name in _PSEUDO:
                continue
            ran = any(counts.get(k) for k in _EXECUTED)
            _merge(agg, str(name), counts, first=ts if ran else "", last=ts if ran else "")
    return agg, covered, counted


def _scan_transcript(path: Path) -> dict:
    """Per-util execution counts + first/last event ts from ONE run level's transcript —
    `path` names the plain file, which `read_events` falls back from to its retention .gz —
    memoized behind the stat fingerprint of both.
    """
    gz = path.with_suffix(path.suffix + ".gz")
    fp = memo.fingerprint([path, gz])
    hit = _transcript_memo.get(str(path))
    if hit is not None and hit[0] == fp:
        return hit[1]
    agg: dict[str, dict] = {}
    # any JSON value a line holds, `read_events`' annotation aside: skip the line, not the file
    events: Sequence[object] = read_events(path)[0]
    for ev in events:
        if not isinstance(ev, dict):
            continue
        payload = ev.get("payload")
        if (ev.get("type") != "observation" or not isinstance(payload, dict)
                or payload.get("kind") != "util"):
            continue
        name = str(payload.get("name") or "")
        if not name or name in _PSEUDO:
            continue
        if payload.get("aborted"):
            continue
        if payload.get("missing"):
            outcome = "missing"
        elif "exit" in payload:
            code = payload.get("exit")
            outcome = ("ok" if code == 0
                       else "usage_error" if code == USAGE_ERROR_EXIT else "error")
        else:
            continue
        ts = str(ev.get("ts") or "")
        ran = outcome in _EXECUTED
        _merge(agg, name, {outcome: 1}, first=ts if ran else "", last=ts if ran else "")
    _transcript_memo[str(path)] = (fp, agg)
    return agg


def _backfill(server: ServerConfig, covered: set[str]) -> tuple[dict, int]:
    """(per-util aggregate, scanned run count) from the retained transcripts of the runs the
    stream has NOT counted, in both homes and at every level of each run tree. One unreadable
    transcript or home is skipped, never allowed to zero the rest.
    """
    agg: dict[str, dict] = {}
    scanned = 0
    read: set[str] = set()
    for home in (server.routines_home, server.conversations_home):
        try:
            if not home.is_dir():
                continue
            for rdir in sorted(home.iterdir()):
                if not rdir.is_dir() or rdir.name.startswith(".") \
                        or not (rdir / "routine.yaml").exists():
                    continue
                runs = rdir / "runs"
                if not runs.is_dir():
                    continue
                for run_dir in sorted(d for d in runs.iterdir() if d.is_dir()):
                    if f"{rdir.name}:{run_dir.name}" in covered:
                        continue
                    scanned += 1
                    for level in memo.run_tree(run_dir):
                        t = level / "transcript.jsonl"
                        read.add(str(t))
                        try:
                            cells = _scan_transcript(t)
                        except Exception:
                            log.warning("util_stats: skipping unreadable transcript %s", t,
                                        exc_info=True)
                            continue
                        for name, cell in cells.items():
                            _merge(agg, name, cell["counts"], cell["first"], cell["last"])
        except Exception:
            log.warning("util_stats: skipping unreadable home %s", home, exc_info=True)
            continue
    # counted by the stream since, or taken by retention. `list()` snapshots the keys in one
    # step: a comprehension over the live dict can meet another request's insert mid-iteration.
    for stale in [key for key in list(_transcript_memo) if key not in read]:
        _transcript_memo.pop(stale, None)
    return agg, scanned


def util_stats(server: ServerConfig) -> dict:
    """The per-util table, most executed first: a row per library util and per counted name no
    longer in the library. What is unknown is None: the dates of a util with no git history, the
    timestamps of one never seen executing.
    """
    home = server.libraries_home
    catalog = {u["name"]: u for u in reads.utils(home)}
    dates = _git_dates(home)
    stream_agg, covered, stream_runs = _stream_utils(server)
    backfill_agg, backfill_runs = _backfill(server, covered)

    merged: dict[str, dict] = {}
    for src in (stream_agg, backfill_agg):
        for name, cell in src.items():
            _merge(merged, name, cell["counts"], cell["first"], cell["last"])

    rows = []
    for name in sorted(set(catalog) | set(merged)):
        cell = merged.get(name) or {"counts": dict.fromkeys(OUTCOMES, 0),
                                    "first": "", "last": ""}
        counts = cell["counts"]
        executed = sum(counts[k] for k in _EXECUTED)
        d = dates.get(name) or {}
        rows.append({
            "name": name,
            "in_library": name in catalog,
            "summary": (catalog.get(name) or {}).get("summary", ""),
            "tags": (catalog.get(name) or {}).get("tags", []),
            "created": d.get("created"),          # None = predates git / never committed
            "revised": d.get("revised"),
            "executed": executed,
            **counts,
            "first_executed": cell["first"] or None,
            "last_executed": cell["last"] or None,
            # None = the Landlock jail, and so is a name the library no longer holds: with its
            # header gone there is nothing to derive a profile from
            "isolation_profile": (
                sandboxprofile.profile_for_needs(calltree.util_needs(home, name))
                if name in catalog else None),
        })
    rows.sort(key=lambda r: (-r["executed"], r["name"]))
    return {"utils": rows, "stream_records": stream_runs, "backfill_runs": backfill_runs,
            **_isolation_cost(rows, server.vm_isolation)}


#: What one call in a micro-VM costs over the Landlock jail: added median latency, and the peak
#: host memory it holds. MEASURED: re-measure them, never adjust them.
_VM_ADDED_MS = 392
_VM_HELD_MB = 179


def _isolation_cost(rows: list[dict], mode: str = "off") -> dict:
    """What selecting the untrusted-input profile costs, from the rows' own counts. The reader
    divides `calls` by the run counts served beside it: the design is bounded by calls per run.
    """
    selected = [r for r in rows if r.get("isolation_profile")]
    calls = sum(r["executed"] for r in selected)
    return {"isolation": {"profile": sandboxprofile.UNTRUSTED_INPUT,
                          "utils": len(selected),
                          "calls": calls,
                          "added_ms_per_call": _VM_ADDED_MS,
                          "held_mb_per_call": _VM_HELD_MB,
                          # what those calls actually get on this host under the configured
                          # mode: the selected set alone would hide a fall back to the jail
                          "effective": sandboxprofile.effective(
                              sandboxprofile.UNTRUSTED_INPUT, mode=mode)}}


def snapshot_path() -> Path:
    """Where the snapshot lives: under XDG_STATE_HOME, which a jailed util can read and
    `.control/` is not. Its reader, the `util-stats` global util, resolves the same path itself.
    """
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "routine-scheduler" / "util-stats.json"


def write_util_stats_snapshot(server: ServerConfig) -> dict:
    """Persist `util_stats(server)` with a `generated` stamp, and return it. Never raises: a
    failed computation still writes a snapshot, marked with its `error`, because an absent file
    says less, and a failed write is only logged.
    """
    try:
        data = {"generated": now_iso(), **util_stats(server)}
    except Exception:
        log.warning("util_stats() failed; writing a degraded snapshot", exc_info=True)
        data = {"generated": now_iso(), "utils": [], "stream_records": 0,
                "backfill_runs": 0, "error": "util_stats computation failed"}
    path = snapshot_path()
    try:
        atomic_write_json(path, data)
    except OSError as exc:
        log.warning("util-stats snapshot write to %s failed: %s", path, exc)
    return data
