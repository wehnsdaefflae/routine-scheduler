"""Is the nightly state snapshot current? The one reader of what `deploy/backup.sh` leaves behind:
a stamp per root for the last attempt and the last completion, and a log of what attempts cost.

Each tier is judged on its own stamps, so a fresh local copy never hides a stale off-box one — the
copy that survives losing this box. A stamp this process cannot read is `unknown`, never `stale`.
The stamps may sit on a network share, so a read can block: never call this on the event loop.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, NamedTuple

from rsched.core.paths import read_jsonl, repo_root
from rsched.core.stamps import instant

#: How long without a completed snapshot before it is stale. More than one missed night: the timer
#: has jitter and a host may be off, and a watchdog that cries over that is one nobody reads.
STALE_AFTER_DAYS = 3

#: The stamp `deploy/backup.sh` writes as its last act on a complete snapshot.
COMPLETED_STAMP = ".rsched-backup-completed"

#: The stamp it writes as its first act, once it has the lock and the share: the attempt.
STARTED_STAMP = ".rsched-backup-started"

#: The heartbeat `deploy/backup/guard.sh` stamps while a run lives, beside the attempts file. No
#: time limit ends a run, so an attempt's age says nothing; a heartbeat that stopped does.
ALIVE_FILE = "backup-alive"

#: How old the heartbeat may be while its run still counts as alive: many of the guard's ticks.
ALIVE_MAX_AGE = timedelta(minutes=10)

#: The outcomes with which an attempt says itself that it ended without a snapshot.
_ENDED_WITHOUT = frozenset({"failed", "killed", "refused"})

#: How far a tier's started stamp may be ahead of the attempt row that closes it: the stamp is
#: written by the tier's own host, the row by this one, and their clocks differ.
_CLOCK_SLACK = timedelta(minutes=2)

#: The instance's own backup settings, untracked and beside `deploy/backup.sh`, which reads them too
#: and refuses a line that is not plain `NAME=value`. `RSCHED_BACKUP_SETTINGS_FILE` names another.
SETTINGS_FILE = "backup.instance"

#: Each tier's label, local first, and the setting that names its root as THIS host sees it.
_TIER_SETTINGS = {"local": "RSCHED_BACKUP_LOCAL", "off-box": "RSCHED_MIRROR"}

#: The file `deploy/backup.sh` appends one row per attempt per tier to, under the routines home's
#: `.control/`, where a sandboxed run can read it: `{at, tier, outcome, elapsed_s}` plus `note` or
#: `transferred`. `outcome` is `complete`, `failed` (the copy or its promotion), `killed` (cut short
#: by a signal or by the run's own guard) or `refused` (the target was no mounted disk, or none was
#: configured). A SIGKILL leaves no row.
ATTEMPTS_FILE = "backup-attempts.jsonl"

#: How a tier's label is spelled in the attempts file.
_ATTEMPT_TIERS = {"local": "local", "off-box": "offbox"}

#: The errnos that mean "this process may not look", as distinct from "it is not there".
_REFUSED_ERRNOS = frozenset({errno.EACCES, errno.EPERM})

State = Literal["ok", "stale", "unknown"]

#: The order tiers are reported in: a serious verdict is never masked by a healthier sibling.
_WORST_FIRST: tuple[State, ...] = ("stale", "unknown", "ok")


class Verdict(NamedTuple):
    """One judgement: `ok` (a snapshot completed inside the window and no attempt since failed),
    `stale` (it did not), or `unknown` (no stamp could be read, so nothing is claimed) — and why.
    """

    state: State
    detail: str


class Stamp(NamedTuple):
    """The newest instant found under a stamp's name and the file that held it, with the roots
    this process was refused. An absent stamp says the backup did not run; a refused one says
    only where the reader stands, so the two are never merged.
    """

    when: datetime | None
    path: Path | None
    refused: list[tuple[Path, str]]


def _settings_file(environ: Mapping[str, str]) -> Path:
    """The file that says where this instance's backups go."""
    named = environ.get("RSCHED_BACKUP_SETTINGS_FILE")
    return Path(named) if named else repo_root() / "deploy" / SETTINGS_FILE


def _settings(environ: Mapping[str, str]) -> dict[str, str]:
    """The tiers' settings that are set, an empty one included, the environment's before the
    file's.
    """
    try:
        lines = _settings_file(environ).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        lines = []                 # as if absent: each tier then reads as not configured
    found = {name.strip(): value.strip() for name, sep, value in (ln.partition("=") for ln in lines)
             if sep}
    return {name: value for name in _TIER_SETTINGS.values()
            if (value := environ.get(name, found.get(name))) is not None}


def backup_tiers(env: Mapping[str, str] | None = None) -> list[tuple[str, Path | None]]:
    """The tiers to judge, each as (label, root), the local one first. A root is None where nothing
    names the tier's target. The off-box tier is left out where the instance runs without one: its
    setting is empty, or names the local root.
    """
    settings = _settings(os.environ if env is None else env)
    local, offbox = (settings.get(name) for name in _TIER_SETTINGS.values())
    tiers: list[tuple[str, Path | None]] = [("local", Path(local) if local else None)]
    if offbox is None or (offbox and offbox != local):
        tiers.append(("off-box", Path(offbox) if offbox else None))
    return tiers


def newest_stamp(name: str, roots: list[Path]) -> Stamp:
    """The newest `name` stamp under any of `roots`."""
    newest: datetime | None = None
    which: Path | None = None
    refused: list[tuple[Path, str]] = []
    for root in roots:
        stamp = root / name
        try:
            text = stamp.read_text(encoding="utf-8").strip()
        except OSError as exc:
            if exc.errno in _REFUSED_ERRNOS:
                refused.append((root, os.strerror(exc.errno or 0)))
            continue
        when = instant(text)
        if when is not None and (newest is None or when > newest):
            newest, which = when, stamp
    return Stamp(newest, which, refused)


def staleness(now: datetime | None = None, roots: list[Path] | None = None, *,
              routines_home: Path | None = None) -> Verdict:
    """The instance's backup state — the one judgement every surface reads.

    Every tier is judged and the worst reported, naming the others; explicit `roots` are judged as
    ONE tier. Of several tiers, a stale one's detail also says what its last attempt cost, read
    from the attempts file of `routines_home`; a caller that names no home does not get that.
    """
    if roots is not None:
        return _judge(now, roots, None, routines_home)
    tiers = backup_tiers()
    judged = [(label, _judge(now, [root], _last_attempt(label, routines_home), routines_home)
               if root else _unconfigured(label))
              for label, root in tiers]
    if len(judged) == 1:
        state, detail = judged[0][1]
        return Verdict(state, f"{detail} (this instance runs the local tier alone)")
    judged.sort(key=lambda row: _WORST_FIRST.index(row[1].state))
    label, worst = judged[0]
    cost = (attempt_detail(label, routines_home)
            if worst.state == "stale" and routines_home is not None else "")
    missing = {other for other, root in tiers if root is None}
    others = "; ".join(f"{other} tier: {'not configured' if other in missing else verdict.state}"
                       for other, verdict in judged[1:])
    return Verdict(worst.state, f"{label} tier: {worst.detail}{cost} (also — {others})")


def _unconfigured(label: str) -> Verdict:
    """The verdict on a tier nothing names a target for: no claim, and what would settle it."""
    return Verdict("unknown", (
        f"no target is configured — `{_TIER_SETTINGS[label]}` is not set in "
        f"{_settings_file(os.environ)}, so this tier is not running"))


def _last_attempt(label: str, routines_home: Path | None) -> dict | None:
    """The newest recorded attempt of the tier labelled `label`; None without a home to read."""
    return None if routines_home is None else newest_attempt(_ATTEMPT_TIERS[label], routines_home)


def _ended(began: datetime, attempt: dict | None) -> str | None:
    """How the attempt that started at `began` says it ended without a snapshot, or None when the
    tier's newest row is a completion, is of an earlier attempt, or cannot be read.
    """
    if attempt is None or attempt.get("outcome") not in _ENDED_WITHOUT:
        return None
    at = instant(attempt.get("at"))
    if at is None or at < began - _CLOCK_SLACK:
        return None
    return str(attempt["outcome"])


def _gone(moment: datetime, began: datetime, home: Path | None) -> str | None:
    """How the attempt that started at `began` shows that it is no longer running, or None while
    it may be: no home was named to look in, the attempt only just began, or its heartbeat is
    fresh or cannot be read.
    """
    if home is None or moment - began <= ALIVE_MAX_AGE:
        return None
    try:
        text = (home / ".control" / ALIVE_FILE).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return "left no row and no heartbeat"
    except OSError:
        return None
    alive = instant(text)
    if alive is None or moment - alive <= ALIVE_MAX_AGE:
        return None
    return f"left no row and its heartbeat stopped {alive.isoformat()}"


def _judge(now: datetime | None, roots: list[Path], attempt: dict | None = None,
           home: Path | None = None) -> Verdict:
    """One verdict over `roots` read as a single tier, whose newest recorded attempt is `attempt`
    and whose run stamps its heartbeat under the routines home `home`.

    An attempt with no completion after it is stale as soon as its own row says how it ended, or
    its run is gone without a row. How long it has been running is never held against it.
    """
    moment = now or datetime.now(UTC)
    done = newest_stamp(COMPLETED_STAMP, roots)
    began = newest_stamp(STARTED_STAMP, roots).when
    if began is not None and (done.when is None or began > done.when):
        ended = _ended(began, attempt)
        how = (f"ended without a snapshot ({ended})" if ended is not None
               else _gone(moment, began, home))
        if how is not None:
            last = (f"the last COMPLETE one finished {done.when.isoformat()} ({done.path})"
                    if done.when is not None else "no snapshot has ever completed")
            return Verdict("stale", (
                f"the state snapshot attempt that started {began.isoformat()} {how}, and "
                f"{last}. What it cost is in `.control/{ATTEMPTS_FILE}`; the unit's own log "
                "needs a shell: `journalctl --user -u rsched-backup`"))
    if done.when is None:
        return Verdict("unknown", _why_unknown(roots, done.refused))
    age = moment - done.when
    if age <= timedelta(days=STALE_AFTER_DAYS):
        return Verdict("ok", f"last complete snapshot {done.when.isoformat()} ({done.path})")
    days = age.days + (1 if age.seconds >= 43200 else 0)
    return Verdict("stale", (
        f"the last COMPLETE state snapshot finished {done.when.isoformat()}, about "
        f"{days} days ago ({done.path}) — rsched-backup.service has not completed since. "
        f"Every attempt and its outcome is in `.control/{ATTEMPTS_FILE}`; the unit's own log "
        "needs a shell: `journalctl --user -u rsched-backup`"))


def _why_unknown(roots: list[Path], refused: list[tuple[Path, str]]) -> str:
    """Why no completion stamp could be read: refused here, or nowhere to be seen."""
    if refused:
        named = "; ".join(f"{root} ({why})" for root, why in refused)
        return (f"{COMPLETED_STAMP} could not be read under {named} — this "
                "process may not look there, which says nothing about the "
                "backup. Check it from a shell that can: "
                "`ls -la <root>` and `journalctl --user -u rsched-backup`")
    looked = ", ".join(str(root) for root in roots)
    return (f"no readable {COMPLETED_STAMP} under any backup root "
            f"({looked or 'none'}) — the share may not be mounted where this "
            "process can see it")


def attempts_path(routines_home: Path) -> Path:
    """Where the attempts file lives: local disk a run may read, never the share itself."""
    return routines_home / ".control" / ATTEMPTS_FILE


def newest_attempt(tier: str, routines_home: Path) -> dict | None:
    """The last recorded attempt of `tier` ("local" / "offbox"), or None. A torn line — what a
    killed backup leaves — is skipped, and an unreadable file is no record.
    """
    rows = read_jsonl(attempts_path(routines_home))
    return next((row for row in reversed(rows) if row.get("tier") == tier), None)


def attempt_detail(label: str, routines_home: Path) -> str:
    """One clause saying what the last attempt of the tier labelled `label` cost, to close a stale
    verdict's detail; empty when none is recorded.
    """
    row = newest_attempt(_ATTEMPT_TIERS[label], routines_home)
    if row is None:
        return ""
    parts = [(f"the last recorded attempt was {row.get('outcome', 'unknown')} after "
              f"{row.get('elapsed_s', '?')}s")]
    if moved := row.get("transferred"):
        parts.append(f"moving {moved}")
    if note := row.get("note"):
        parts.append(str(note))
    return ". " + ", ".join(parts) + f" ({ATTEMPTS_FILE})"
