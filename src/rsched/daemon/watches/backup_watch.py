"""Does the nightly state snapshot still happen? The one reader of backup state.

`rsched-backup.service` failed every night from 2026-09-12 to 2026-10-01 — nineteen nights with no
snapshot — and nobody saw it until a deploy session happened to read the journal. The cause was not
a broken indicator; it was the ABSENCE of one: a grep for `rsched-backup`, `backup-completed` or
`backup_completed` over `src/` and `static/` returned zero hits, so nothing anyone clicks in the
console, and no routine, could tell a healthy instance from an unbacked one (F602).

`deploy/backup.sh` already writes the fact: on a COMPLETE snapshot it stamps
`<root>/.rsched-backup-completed` with an ISO timestamp — the last line of the run, after the
snapshot took its date and `latest` moved. So the check is reading that file and comparing it to the
clock. This module does only that, because the two ends of the problem want different mechanisms and
only one of them is ours:

- a backup that FAILED tonight is the unit's own business, and systemd's `OnFailure=` pushes it to
  the operator's phone — the half that still works when this daemon is down, which is exactly when a
  backup failure matters most (`deploy/rsched-backup-failed.service`);
- a backup that has not COMPLETED for days is a standing state, and it belongs where every other
  "something due did not happen" fact already lives: the health stream, whose `BLOCKED_EVENTS` the
  console renders without being recompiled (`readmodels/health_stream`). A silence of three weeks
  must not be reachable again by either path failing alone.

`staleness` has a SECOND reader since R2428: `rsched postdeploy`'s `backup-freshness` check, which
reports this verdict to an operator standing at a box he has just deployed. It is the same
judgement deliberately — one reader of backup state — read for a different decision, and it
differs in one place: an UNKNOWN (no readable stamp) is a FAIL there and claims nothing here. Both
readings follow from F602. For a health event filed off a 5-second tick, a share this process
cannot see is not evidence that a backup failed; for a person inspecting the instance, the absence
of the indicator IS the finding, because that absence is precisely what hid nineteen nights.

STALE_AFTER_DAYS is 3 rather than 1: the nightly timer has a 15-minute jitter, a host can be off for
a night, and a watchdog that cries after one missed night is one nobody reads by the second week.
Three nights is still three weeks early.

That window is for a night that never STARTED. A night that started and did not finish is evidence,
not jitter, and waiting three days for it is how 2026-10-24 to 10-29 went: every run was killed at
the unit's time limit, `rsched postdeploy` on 10-25 read a 29-hour-old stamp as PASS with two
failed runs already in the journal, and the first `backup_stale` came on day three. So `backup.sh`
also stamps the ATTEMPT (`.rsched-backup-started`) as its first act, and an attempt that began
after the last completion and longer ago than any run may last (ATTEMPT_BOUND_HOURS — the unit's
`TimeoutStartSec`) is stale at once. A killed run writes nothing on its way out, so this inference
is the one record of a failed night that needs no trap to have run.

The event is filed AT MOST ONCE A DAY while the condition holds (`_last_filed`): the daemon ticks
every 5 s, and a row per tick would bury the stream it is meant to make legible — the same rule
`tickguard` applies to a failing item. A stamp that becomes fresh again clears the memory, so the
next staleness is reported rather than swallowed.

THE WATCH'S VERDICT IS THE ONE THE CONSOLE READS. `/api/health/blocked` asks whether a
`backup_stale` row still holds (`web/operator_conditions`), and it used to answer by calling
`staleness()` itself — four stamp reads, two of them on the off-box share over sshfs, inside every
request. That made it the console's slowest request (≈8,000 client-side slow traces in 14 days,
≈490 server rows over 2 s in 30), and 14 of the 20 retained slow-samples caught the request thread
in `newest_stamp`'s `open`/`read_text`. So the read now happens HERE and only here, once every
`CHECK_EVERY_S`, in a worker thread (`asyncio.to_thread` — the tick used to run it ON the event
loop, every 5 s), and a request reads the kept verdict (`BackupWatch.current`). A verdict is
CURRENT only while it is younger than `VERDICT_MAX_AGE_S`: a check that raised clears it, one that
never finished (a wedged share holds its thread, and `_off_tick` starts no second one) lets it age
out, and before the first check there is none — every one of those reads as UNKNOWN, never as the
last `ok`, so a share that stopped answering cannot keep a backup looking fresh. A days-scale
judgement read up to `VERDICT_MAX_AGE_S` late changes nothing an operator could act on.

THAT LATCH MAKES THIS A STANDING CONDITION, and the blocked-work fold is told so rather than
inferring it (`readmodels/blocked_kinds`, R3418): its rows are one fact that stayed true, so
their COUNT would measure how long the daemon happened to be up — a nineteen-night gap read as
`19`, the same magnitude as nineteen distinct refused fires, and an instance that restarts often
would report a smaller problem. The fold therefore reports this row's SPAN and no count. Nothing
about the cadence here changed; what changed is that the unit is now declared where it is known.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic

from rsched.config import ServerConfig
from rsched.core.stamps import instant
from rsched.health.health_events import log_health_event

from .backup_attempts import ATTEMPTS_FILE, attempt_detail

log = logging.getLogger("rsched.daemon")

#: How long without a completed snapshot before the instance says so. See the module note.
STALE_AFTER_DAYS = 3

#: How often the daemon re-reads the stamps. The tick is 5 s; a stamp moves twice a night.
CHECK_EVERY_S = 60.0

#: How old a kept verdict may be and still be served (`BackupWatch.current`). Five missed checks:
#: past this the share has stopped answering this process, and that is UNKNOWN, not the last `ok`.
VERDICT_MAX_AGE_S = 300.0

#: The stamp `deploy/backup.sh` writes as its last act on a complete snapshot.
COMPLETED_STAMP = ".rsched-backup-completed"

#: The stamp it writes as its first act, once it has the lock and the share: the attempt.
STARTED_STAMP = ".rsched-backup-started"

#: How long one attempt may run before the unit kills it — `TimeoutStartSec` in
#: deploy/rsched-backup.service, which a test holds this to. An attempt older than this with no
#: completion after it did not complete.
#:
#: SIX, not four, because a HEALTHY off-box night now takes longer than four hours: the last
#: successful run took 15,742 s (4.37 h) and completed normally, so a four-hour bound called a
#: running backup failed every night — the exact failure mode the equality test below warns
#: about, in the direction that produces false alarms. The host has been running six for a
#: while through a drop-in; this is the repo catching up to what it enforces, so nothing about
#: the time a backup is actually allowed changes here. Raising it further is not free: the
#: off-box tier starts at 01:01 and `tag-fs` feeds from the same share at 07:15, so a bound past
#: six hours can collide with another routine's window and is an operator decision, not a
#: maintenance edit.
ATTEMPT_BOUND_HOURS = 6

#: The TWO TIERS the shipped unit writes (R3204, operator 2026-11-05): the local disk every night,
#: and the off-box share mirrored from it afterwards. A host that moved either sets `RSCHED_MIRROR`
#: / `RSCHED_BACKUP_LOCAL`, which `backup_tiers` reads first. A root this process cannot see at all
#: (the disk is not mounted where the daemon runs) reports UNKNOWN for that tier, never stale:
#: claiming a backup failed because we cannot see its disk would be the invention F480 removed from
#: the boot reap.
DEFAULT_LOCAL_ROOT = "/mnt/usb500/rsched-backup"
DEFAULT_ROOT = "/mnt/sshd_volume1/rsched-backup"


def backup_tiers(env: dict[str, str] | None = None) -> list[tuple[str, Path]]:
    """The tiers to judge, each as (label, root) — the local disk first, then the off-box share.

    EACH TIER IS JUDGED ON ITS OWN STAMPS, and that is the point of this shape. Taking the newest
    stamp across both roots — which is what this module did while there was only ever one real
    root — would let a local snapshot that completed minutes ago report `ok` for an off-box copy
    that has not completed for a week. That is exactly the silence F602 was about, with a fresh
    number in front of it: the off-box tier is the one that survives losing this box, so its
    staleness is the more serious of the two and must not be maskable by the cheaper one.
    """
    #: Labels by POSITION, over whatever `backup_roots` answers — which keeps that function the
    #: ONE place the roots are decided, and keeps it as the seam a test replaces (it has been
    #: one since F602). A host that overrode only one root still gets both labelled in order.
    labels = ("local", "off-box")
    roots = backup_roots(env)
    return [(labels[i] if i < len(labels) else f"tier {i + 1}", root)
            for i, root in enumerate(roots)]


def backup_roots(env: dict[str, str] | None = None) -> list[Path]:
    """The candidate backup roots, in the order they are tried: the local tier, then the off-box
    one. `RSCHED_BACKUP_LOCAL` / `RSCHED_MIRROR` override them for a host that moved either.
    """
    environ = env if env is not None else dict(os.environ)
    seen: list[Path] = []
    for raw in (environ.get("RSCHED_BACKUP_LOCAL") or DEFAULT_LOCAL_ROOT,
                environ.get("RSCHED_MIRROR") or DEFAULT_ROOT):
        if raw and Path(raw) not in seen:
            seen.append(Path(raw))
    return seen


#: The errnos that mean "this process may not LOOK", as distinct from "it is not there": a
#: Landlock/permission refusal on the open or on the directory traversal. EROFS and friends are
#: deliberately absent — they are not refusals of a READ.
_REFUSED_ERRNOS = frozenset({errno.EACCES, errno.EPERM})


def newest_stamp(name: str, roots: list[Path]
                 ) -> tuple[datetime | None, Path | None, list[tuple[Path, str]]]:
    """The newest instant any root's `name` stamp holds, which stamp said so, and the roots this
    process was REFUSED — (None, None, []) when no root holds a readable stamp and none refused
    (an unmounted share, a host that never ran a backup, or — for the attempt stamp — a
    backup.sh older than it).

    THE THIRD VALUE EXISTS BECAUSE THE TWO ARE OPPOSITE FINDINGS (the operator, 2026-11-06:
    "Both: I will do the sudo part AND you build the ENOENT/EACCES split"). Every `OSError` used
    to become `continue`, so "the stamp is not there" and "I am not allowed to read it" produced
    identical output — and the detail then asserted one cause out of three ("the share may not be
    mounted"). For the local tier that was simply wrong: the disk IS mounted and the directory IS
    owned by the daemon's uid, but `/mnt/usb500` is outside every routine run's read roots, so
    `stat` answers while `open` raises EACCES, and no run could tell. An absent stamp means the
    backup did not run; a refused one means nothing about the backup and everything about where
    the reader is standing — one calls for `journalctl`, the other for a root.
    """
    newest: datetime | None = None
    which: Path | None = None
    blocked: list[tuple[Path, str]] = []
    for root in roots:
        stamp = Path(root) / name
        try:
            text = stamp.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            continue                      # no stamp here: the ordinary "it did not run" case
        except OSError as exc:
            if exc.errno in _REFUSED_ERRNOS:
                blocked.append((Path(root), os.strerror(exc.errno or 0)))
            continue
        when = instant(text)
        if when is not None and (newest is None or when > newest):
            newest, which = when, stamp
    return newest, which, blocked


#: Worst first: a tier's verdict is reported in this order, so the serious one is never masked by
#: a healthier sibling. `unknown` ranks below `stale` deliberately — it claims nothing.
_WORST_FIRST = ("stale", "unknown", "ok")


def staleness(now: datetime | None = None, roots: list[Path] | None = None) -> tuple[str, str]:
    """The instance's backup state as (state, detail) — ONE judgement, so this check and any later
    surface read the same verdict.

    `state` is `ok` (a snapshot completed inside the window and no attempt since has failed),
    `stale` (the last one completed too long ago, OR an attempt after it did not complete) or
    `unknown` (no stamp of either kind can be read — nothing is claimed about the backup).

    With no explicit `roots` this judges EVERY TIER separately (`backup_tiers`) and reports the
    WORST, with the tier named in the detail — a fresh local snapshot must not report `ok` for an
    off-box copy that is a week behind. `roots` still means "judge these roots as one", which is
    what a caller testing the stamp arithmetic wants.
    """
    if roots is None:
        tiers = backup_tiers()
        # ONE root is one tier: judged exactly as before, with no tier label in the detail. That
        # is what a host with a single backup target gets, and what a test replacing
        # `backup_roots` with one directory gets — the seam keeps its old meaning.
        if len(tiers) > 1:
            judged = [(label, *_tier_staleness(now, [root])) for label, root in tiers]
            judged.sort(key=lambda row: _WORST_FIRST.index(row[1]))
            worst_label, worst_state, worst_detail = judged[0]
            others = "; ".join(f"{label} tier: {state}" for label, state, _ in judged[1:])
            # D299: a stale verdict also says what the last attempt COST, from the record
            # backup.sh appends where a run can read it. Only for a stale one — an `ok` verdict
            # has nothing to diagnose, and `unknown` means this process could not read the
            # stamps, so an attempt row would be answering a question nobody asked.
            cost = attempt_detail(worst_label) if worst_state == "stale" else ""
            return worst_state, (f"{worst_label} tier: {worst_detail}{cost}"
                                 + (f" (also — {others})" if others else ""))
    return _tier_staleness(now, roots)


def _tier_staleness(now: datetime | None, roots: list[Path] | None) -> tuple[str, str]:
    """One verdict over `roots` read as a single tier — the stamp arithmetic, unchanged."""
    candidates = roots if roots is not None else backup_roots()
    when, stamp, blocked = newest_stamp(COMPLETED_STAMP, candidates)
    began, _, _ = newest_stamp(STARTED_STAMP, candidates)
    moment = now or datetime.now(UTC)
    unfinished = (began is not None and (when is None or began > when)
                  and moment - began > timedelta(hours=ATTEMPT_BOUND_HOURS))
    if unfinished and began is not None:
        last = (f"the last COMPLETE one finished {when.isoformat()} ({stamp})" if when is not None
                else "no snapshot has ever completed")
        return "stale", (f"the state snapshot attempt that started {began.isoformat()} did not "
                         f"complete within {ATTEMPT_BOUND_HOURS}h, and {last}. What it cost is in "
                         f"`.control/{ATTEMPTS_FILE}`; the unit's own log needs a shell: "
                         "`journalctl --user -u rsched-backup`")
    if when is None:
        looked = ", ".join(str(r) for r in candidates)
        if blocked:
            # REFUSED, not absent: say so instead of asserting the mount theory. `unknown` is
            # still the right STATE — nothing is claimed about the backup either way — so the
            # distinction lives here, where a person reads it and reaches for the right tool.
            refused = "; ".join(f"{root} ({why})" for root, why in blocked)
            return "unknown", (f"{COMPLETED_STAMP} could not be read under {refused} — this "
                               "process may not look there, which says nothing about the "
                               "backup. Check it from a shell that can: "
                               "`ls -la <root>` and `journalctl --user -u rsched-backup`")
        return "unknown", (f"no readable {COMPLETED_STAMP} under any backup root "
                           f"({looked or 'none'}) — the share may not be mounted where this "
                           "process can see it")
    age = moment - when
    if age <= timedelta(days=STALE_AFTER_DAYS):
        return "ok", f"last complete snapshot {when.isoformat()} ({stamp})"
    days = age.days + (1 if age.seconds >= 43200 else 0)
    return "stale", (f"the last COMPLETE state snapshot finished {when.isoformat()}, about "
                     f"{days} days ago ({stamp}) — rsched-backup.service has not completed since. "
                     "Read it with `journalctl --user -u rsched-backup`")


class BackupWatch:
    """The daemon's backup check: one stamp read every CHECK_EVERY_S, off the event loop; one
    health event per day while the snapshot is stale; and the verdict the console reads.
    """

    def __init__(self, server: ServerConfig) -> None:
        self.server = server
        self._last_filed: datetime | None = None
        self._last_check: float | None = None          # monotonic stamp of the last check
        #: (state, detail, monotonic when read) — replaced whole, so a reader on another thread
        #: sees one check's verdict or the next one's, never half of each.
        self._verdict: tuple[str, str, float] | None = None

    def current(self) -> tuple[str, str] | None:
        """The last check's (state, detail), or None when there is no CURRENT one — never
        checked, the last check raised, or it is older than VERDICT_MAX_AGE_S. None is UNKNOWN:
        a caller must not read it as a fresh backup. Reads memory only, so a request may call it.
        """
        kept = self._verdict
        if kept is None or monotonic() - kept[2] > VERDICT_MAX_AGE_S:
            return None
        return kept[0], kept[1]

    async def tick(self) -> None:
        """The scheduler's 5-second entry: a check once every CHECK_EVERY_S."""
        now = monotonic()
        if self._last_check is not None and now - self._last_check < CHECK_EVERY_S:
            return
        self._last_check = now
        await self.check()

    async def check(self) -> None:
        """Read the stamps in a worker thread, keep the verdict, and file the event if it is due.
        Never raises into the tick: a check about a backup must not be the thing that stops the
        scheduler.
        """
        try:
            state, detail = await asyncio.to_thread(staleness)
        except Exception:
            self._verdict = None        # this check told us nothing: unknown, not the last answer
            log.exception("backup-watch: reading the completion stamp raised")
            return
        self._verdict = (state, detail, monotonic())
        if state != "stale":
            self._last_filed = None     # fresh (or unknown) again: the next staleness is reported
            return
        now = datetime.now(UTC)
        if self._last_filed is not None and now - self._last_filed < timedelta(days=1):
            return
        self._last_filed = now
        log_health_event(self.server.routines_home, "backup_stale",
                         routine="", run_id="", detail=detail)
        log.warning("backup-watch: %s", detail)
