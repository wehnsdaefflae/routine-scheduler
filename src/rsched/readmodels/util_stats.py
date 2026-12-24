"""Per-util execution statistics for the Stats tab — the answers to "exists since when,
last revised when, how often executed / successful / mis-called / permission-blocked,
first and last executed when" for every global util.

Three sources, no database (stat-fingerprint memos in the registry.py idiom):

- **Library git history** (one `git log --name-only -- utils` walk, memoized on the
  library repo's reflog — every commit and every pull appends to it): created = the oldest
  commit touching `utils/<name>/`, last revised = the newest.
- **The workflow-usage stream** (durable — survives run retention): records carry a
  per-run `utils` outcome breakdown from RunContext.util_stats. A record that HAS the
  `utils` key marks its run as counted at the source; such runs are never re-derived
  from transcripts.
- **Retained transcripts** (backfill for pre-stream history): runs the stream has not
  counted are scanned for util observations — every transcript in the run tree, nested
  children and gzip included, memoized per file behind an (inode, mtime, size)
  fingerprint, so each terminal transcript is parsed once per process. Backfill sees
  executions only; rejected/denied calls never became observations pre-stream, so those
  counts honestly start at the stream's adoption.

Outcome vocabulary (RunContext.count_util): ok / error (non-zero exit) / usage_error
(exit 2 — argparse's bad-arguments convention, the "called with wrong syntax" signal) /
missing (no such util) / denied (permission refusal) / rejected (malformed action). A call its
run's abort ended (`aborted` on the observation) is not counted — live or backfilled — since it
says nothing about the util.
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
from rsched.execution import utils_run
from rsched.git import libgit
from rsched.library import library_reads
from rsched.runs.transcript import read_events
from rsched.sandbox import sandboxprofile
from rsched.utils.utils_lib import USAGE_ERROR_EXIT

log = logging.getLogger("rsched.util_stats")

OUTCOMES = ("ok", "error", "usage_error", "missing", "denied", "rejected")
_EXECUTED = ("ok", "error", "usage_error")   # outcomes where the util actually ran
_PSEUDO = ("list", "show")                   # catalog discovery, not execution

# A stat-validated memo (see rsched/runs/registry.py): re-decided from the filesystem on every
# lookup, so the disk stays the source of truth, and terminal transcripts never change, so
# each is parsed exactly once per process. Its own dict rather than `memo.memoized`, whose
# bound is sized for read models and would be flooded by one entry per transcript. Each
# backfill pass prunes it to the transcripts that pass read, so it holds the runs the
# stream has not counted yet — never every transcript the process has ever seen.
_transcript_memo: dict[str, tuple[tuple, dict]] = {}


def _git_dates(home: Path) -> dict[str, dict]:
    """Map util name → {created, revised} (ISO committer dates) for every util that ever
    lived in the library repo, from ONE `git log` walk over utils/. Empty when the
    library has no git history.

    Memoized on the repo's reflog, like the recipe log and the recipe baseline: every commit
    and every pull appends to `.git/logs/HEAD`, so a stat says whether HEAD moved without
    the `git rev-parse` per call that asking git would cost.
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
    """(per-util aggregate, counted root run ids, counted run count) from the durable
    stream. A run whose record carries the `utils` key was counted at the source — its root
    run id (`slug:ts`) marks the whole run dir (subruns included: their records carry the
    key from the same engine version) as covered for the transcript backfill.

    Read per RUN (`usage_runs`), never per leg: a resumed leg reseeds the run's util counts
    from the leg before it, so each leg's record carries the run's CUMULATIVE histogram, and
    summing the legs counted a ten-reply conversation's ten calls as 55.
    """
    from rsched.runs.usage_stream import usage_runs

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
    """Scan retained transcripts of runs the stream has NOT counted (pre-stream
    history) — both homes, every level of each run tree (`memo.run_tree`: a child's
    children nest under its own `sub/`). Returns (per-util aggregate, scanned run count).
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
                        except Exception:  # ONE corrupt transcript must not raise out of
                            # util_stats() and zero the whole snapshot — skip it, keep the rest
                            log.warning("util_stats: skipping unreadable transcript %s", t,
                                        exc_info=True)
                            continue
                        for name, cell in cells.items():
                            _merge(agg, name, cell["counts"], cell["first"], cell["last"])
        except Exception:  # a whole home we cannot even ENUMERATE (perms, races, a
            # conversations_home surprise) must not raise out of util_stats() and zero the
            # snapshot — skip that home, keep whatever the other home contributed
            log.warning("util_stats: skipping unreadable home %s", home, exc_info=True)
            continue
    # counted by the stream since, or taken by retention. `list()` snapshots the keys in one
    # step: a comprehension over the live dict can meet another request's insert mid-iteration.
    for stale in [key for key in list(_transcript_memo) if key not in read]:
        _transcript_memo.pop(stale, None)
    return agg, scanned


def util_stats(server: ServerConfig) -> dict:
    """The Stats tab's per-util table: one row per library util (plus rows for counted
    names no longer in the library), honest about unknowns — a util with no git history
    has no created/revised date, one never seen executing has zero counts and no
    first/last timestamps.
    """
    home = server.libraries_home
    catalog = {u["name"]: u for u in library_reads.utils(home)}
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
            # D170 phase 2: the isolation profile this util's calls would select (None =
            # the Landlock jail, which is 95% of the stream). Beside the util's own call
            # counts on purpose — the selected set's COST is the product of the two, and
            # that product is the only thing the operator's "a few calls per run" can be
            # checked against. A name no longer in the library gets None: its header is
            # gone, so there is nothing to derive and no call left to select.
            "isolation_profile": (
                sandboxprofile.profile_for_needs(utils_run.util_needs(home, name))
                if name in catalog else None),
        })
    rows.sort(key=lambda r: (-r["executed"], r["name"]))
    return {"utils": rows, "stream_records": stream_runs, "backfill_runs": backfill_runs,
            **_isolation_cost(rows, server.vm_isolation)}


#: Phase 1's measured per-call figures for the micro-VM path, in the units the arithmetic
#: below reports: the ADDED latency over the Landlock jail (453.9 ms vs 61.8 ms median) and
#: the peak host RSS one concurrent call held. Named constants rather than inline numbers
#: because they are a MEASUREMENT with a date — re-measure them, do not adjust them to taste
#: (the phase-1 measurement report, kept with the item).
_VM_ADDED_MS = 392
_VM_HELD_MB = 179


def _isolation_cost(rows: list[dict], mode: str = "off") -> dict:
    """What selecting the untrusted-input profile would COST, from the rows' own counts.

    The ruling that authorized phase 2 bounds the design by a RATE ("affordable for a few
    calls per run and not for all of them"), so what matters is calls PER RUN, not a share
    of all calls — a share says nothing about what one run waits for. The denominator is
    the reading's own `stream_records` + `backfill_runs`, which the caller already reports
    beside this; the division belongs where both are in hand rather than being duplicated
    here with one of them out of reach.
    """
    selected = [r for r in rows if r.get("isolation_profile")]
    calls = sum(r["executed"] for r in selected)
    return {"isolation": {"profile": sandboxprofile.UNTRUSTED_INPUT,
                          "utils": len(selected),
                          "calls": calls,
                          "added_ms_per_call": _VM_ADDED_MS,
                          "held_mb_per_call": _VM_HELD_MB,
                          # The selected set is a plan; THIS is what those calls actually get
                          # on this host under the configured mode. A reading that showed the
                          # set alone would read identically whether the escalation was in
                          # force or silently falling back to the jail.
                          "effective": sandboxprofile.effective(
                              sandboxprofile.UNTRUSTED_INPUT, mode=mode)}}


def snapshot_path() -> Path:
    """Canonical on-disk location of the util-stats snapshot — the SINGLE persisted copy of
    the `util_stats` computation that both the Stats tab and any routine (through the
    `util-stats` global util) read, so the two never diverge.

    Lives under XDG_STATE_HOME (default ~/.local/state) on purpose: a Landlock-jailed util
    subprocess can read ~/.local/state (sandbox._HOME_RW) but NOT the routines_home/.control
    daemon-state area, so a routine's `util-stats` call could never reach a snapshot kept
    under .control/. This same resolution is mirrored by the `util-stats` util.
    """
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "routine-scheduler" / "util-stats.json"


def write_util_stats_snapshot(server: ServerConfig) -> dict:
    """Compute `util_stats(server)` once and persist it (atomic replace) to
    `snapshot_path()`, stamped with a `generated` ISO timestamp. Returns the snapshot dict.

    ONE caller: `daemon/watches/util_stats_watch.py`, debounced on run events, in a thread. It used
    to be every engine at its own run end, which made each run in the fleet pay for a git walk, a
    parse of the whole usage stream and a scan of every un-counted transcript — to produce a file no
    engine reads.

    Best-effort on the WRITE — an I/O error is swallowed so a caller for whom this is only
    telemetry can never be broken by it — but the computed data is always returned.
    """
    try:
        data = {"generated": now_iso(), **util_stats(server)}
    except Exception:
        # util_stats() must NEVER prevent the snapshot from existing: it is evaluated
        # before the write guard below, so any raise here (e.g. a home that cannot be
        # enumerated) would otherwise propagate into the best-effort run-finish hook and
        # yield NO file at all, silently, forever. A degraded snapshot (dir + file created,
        # marked with the error) is strictly more observable than an absent one.
        log.warning("util_stats() failed; writing a degraded snapshot", exc_info=True)
        data = {"generated": now_iso(), "utils": [], "stream_records": 0,
                "backfill_runs": 0, "error": "util_stats computation failed"}
    path = snapshot_path()
    try:
        atomic_write_json(path, data)
    except OSError as exc:
        # Silent-by-design (telemetry must never break a finished run) — but a PERSISTENT
        # write failure, e.g. an unwritable state dir (a root-owned ~/.local blocks the
        # mkdir of ~/.local/state), otherwise leaves the Stats tab and the util-review
        # routine permanently empty with NO clue. Leave a breadcrumb so it is diagnosable.
        log.warning("util-stats snapshot write to %s failed: %s", path, exc)
    return data
