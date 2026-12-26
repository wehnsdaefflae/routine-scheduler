"""The post-deploy checklist's verdicts: is the instance now running healthy, and is what it serves
what was built?

Every function is pure over what `postdeploy_probe` read, so each verdict is testable without a
live instance. The exit code means one thing: the operator must act before leaving this deploy.
FAIL says so; NOTE is for what he should see and need not act on, and never moves the exit code.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

#: The three verdicts a line can carry.
PASS, NOTE, FAIL = "PASS", "NOTE", "FAIL"

SERVED_IDENTITY = "served-identity"
BUILD_SKEW = "build-skew"
ZONE_DATABASE = "zone-database"
SCHEDULER_CODE = "scheduler-code"
BACKUP_FRESHNESS = "backup-freshness"
STATE_PATH_OWNERSHIP = "state-path-ownership"
MODEL_CHAIN_DEPTH = "model-chain-depth"

#: The checklist in reading order: what answered, whether it is the build that was deployed, then
#: the standing conditions. `postdeploy_probe.run_checks` and deploy/DOCKER.md list the same ones.
CHECK_NAMES = (SERVED_IDENTITY, BUILD_SKEW, ZONE_DATABASE, SCHEDULER_CODE, BACKUP_FRESHNESS,
               STATE_PATH_OWNERSHIP, MODEL_CHAIN_DEPTH)

#: The record, under the routines home: one JSON row per checklist run, typed or at boot.
RECORD_FILE = ".control/postdeploy.jsonl"


@dataclass(frozen=True)
class Check:
    """One checklist entry's outcome. `detail` is for someone who will not open the source: the
    value seen, where it was seen, and what to do.
    """

    name: str
    verdict: str
    detail: str

    def line(self) -> str:
        """The operator's line, verdict first so a column of them scans."""
        return f"{self.verdict:<4}  {self.name:<21} {self.detail}"


@dataclass(frozen=True)
class PathStat:
    """One state path as `os.stat` saw it. `uid` is -1 when the path does not exist, so a missing
    home never reads as owned by root.
    """

    path: str
    exists: bool
    uid: int = -1


#: Each way of getting no status (`postdeploy_probe.read_status` names them) as the operator's next
#: move: a busy daemon and a wrong host need different ones.
NO_ANSWER = {
    "refused": "nothing is listening there — check you are on the right host and that the "
               "container is up (`docker compose ps`)",
    "timeout": "it took the connection and sent no status — the daemon is up but busy (`docker "
               "logs rsched | grep 'slow request'` names what holds it); rerun in a minute",
    "server-error": "it answered with a server error — `docker logs rsched` has the traceback",
    "auth": "it refused this config's token — that instance is not this config's",
    "bad-url": "that is not an http(s) url — pass --url http://host:port",
    "not-status": "what answered is not an rsched /api/status — a different service is there",
}


def served_identity(url: str, status: dict | None, source: str, why: str = "",
                    attempts: int = 1) -> Check:
    """Which instance answered, and where its address came from — so nobody reads the rest of the
    checklist about the wrong machine. `why` is a `NO_ANSWER` key; `attempts` is how often it was
    asked.
    """
    if status is None:
        tried = f" in {attempts} attempts" if attempts > 1 else ""
        cause = NO_ANSWER.get(why, "check you are on the right host and that the container is "
                                   "up (`docker compose ps`)")
        return Check(SERVED_IDENTITY, FAIL,
                     f"no answer from {url} ({source}){tried}: {cause} — nothing below is a "
                     "verdict about the instance you deployed")
    version = str(status.get("version") or "")
    build = str(status.get("build") or "")
    where = f"{url} ({source})"
    if not version:
        return Check(SERVED_IDENTITY, NOTE,
                     f"{where} answered, but its payload carries no `version` — this is not an "
                     "rsched /api/status, so you may be talking to a different service")
    tz, active = str(status.get("server_tz") or "?"), status.get("active_runs")  # {slug: run}
    runs = len(active) if isinstance(active, dict) else None
    return Check(SERVED_IDENTITY, PASS,
                 f"{where} — rsched {version}, build {build or '(no git stamp)'}, tz {tz}"
                 + (f", {runs} run(s) active" if runs is not None else ""))


def build_skew(status: dict | None, checkout_version: str, checkout: str = "") -> Check:
    """Does the daemon serve the build it was deployed from?

    Two readings, either fatal: the served version against the checkout's, and the daemon's own
    stamp comparison (`build_skew` on /api/status). The second is false whenever a stamp is missing,
    so neither is trusted alone. No status is a NOTE: `served_identity` already holds that finding.
    """
    if status is None:
        return Check(BUILD_SKEW, NOTE,
                     "not determined — /api/status did not answer, so the served build is "
                     "unknown (see served-identity above)")
    served = str(status.get("version") or "")
    booted = str(status.get("build") or "")
    disk = str(status.get("disk_build") or "")
    at = f" at {checkout}" if checkout else ""
    if served and checkout_version and served != checkout_version:
        return Check(BUILD_SKEW, FAIL,
                     f"the daemon serves {served} and the checkout{at} is {checkout_version} — "
                     "the deploy did NOT relaunch the process (or it relaunched from another "
                     "tree). `docker compose up -d` never reloads bind-mounted code")
    if status.get("build_skew"):
        return Check(BUILD_SKEW, FAIL,
                     f"the process booted at build {booted or '(unknown)'} and its checkout is "
                     f"now at {disk or '(unknown)'} — /static is served live from the checkout "
                     "while every Python object stays at the boot build. Replace the "
                     "process: `rsched drain && docker compose up -d`")
    if not checkout_version:
        return Check(BUILD_SKEW, NOTE,
                     f"the daemon serves {served or '(unknown)'}, but `__version__` could not be "
                     f"read from the checkout{at} — only the daemon's own stamp comparison was "
                     "available, and it claims nothing when a stamp is missing")
    if not booted or not disk:
        return Check(BUILD_SKEW, NOTE,
                     f"the daemon serves {served}, which matches the checkout{at}; it has no git "
                     "stamp, so a checkout that moved SINCE the boot cannot be seen from here")
    return Check(BUILD_SKEW, PASS,
                 f"the daemon serves {served} at build {booted}, and its checkout{at} is the same "
                 "build — the deploy landed")


def zone_database(offsets: dict[str, tuple[timedelta, timedelta] | None]) -> Check:
    """Does the zone named UTC mean UTC where this ran? `offsets` holds what each of its names is
    off by in January and in July, None for a name the zone database does not have.

    Both seasons, because a host zone can agree with UTC in one of them.
    """
    wrong = [f"`{name}` reads {_signed(pair[0])} in January and {_signed(pair[1])} in July"
             for name, pair in offsets.items() if pair and any(pair)]
    if wrong:
        return Check(ZONE_DATABASE, FAIL,
                     f"{'; '.join(wrong)} — the local-time bind mount landed on the zone "
                     "database's own UTC entry, so whatever asks for UTC by name in this container "
                     "gets the host's local time. Rebuild the images and recreate the containers: "
                     'deploy/DOCKER.md, "Local time"')
    missing = [f"`{name}`" for name, pair in offsets.items() if pair is None]
    if missing:
        return Check(ZONE_DATABASE, NOTE,
                     f"not determined — the zone database here has no {' and no '.join(missing)}")
    return Check(ZONE_DATABASE, PASS,
                 f"{' and '.join(f'`{name}`' for name in offsets)} mean UTC here, in January and "
                 "in July")


def _signed(offset: timedelta) -> str:
    """An offset as `+02:00`."""
    minutes = round(offset.total_seconds() / 60)
    return f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def scheduler_code(exposed: list[str], shared: list[str]) -> Check:
    """Could a jailed command change what the scheduler executes? `exposed` are its folders inside
    one every jail may write, `shared` its package files that have a second name.
    """
    if exposed:
        return Check(SCHEDULER_CODE, FAIL,
                     f"the scheduler runs from {', '.join(exposed)}, inside a folder every jailed "
                     "command may write, so a run could change code that runs outside the jail. "
                     "Move the checkout, its environment or its Python out of the temporary "
                     "folders")
    if shared:
        return Check(SCHEDULER_CODE, FAIL,
                     f"{len(shared)} installed package file(s) are hard links ({shared[0]}), so a "
                     "run that may write another environment on this disk could change them there. "
                     "Give the scheduler its own copies, in its checkout: `uv sync --reinstall`")
    return Check(SCHEDULER_CODE, PASS,
                 "no jailed command can write the scheduler's interpreter, packages or source, "
                 "unless a routine is granted their folder")


def backup_freshness(state: str, detail: str) -> Check:
    """`readmodels/backup_state.staleness`'s verdict as a post-deploy finding.

    An unreadable record is a FAIL here, where the daemon's backup watch claims nothing: to a person
    standing at the box, an absent indicator is itself the finding.
    """
    if state == "ok":
        return Check(BACKUP_FRESHNESS, PASS, detail)
    if state == "stale":
        return Check(BACKUP_FRESHNESS, FAIL,
                     f"{detail} — this instance is UNPROTECTED right now, whichever night it "
                     "broke")
    if state == "unknown":
        return Check(BACKUP_FRESHNESS, FAIL,
                     f"{detail} — the ABSENCE of the record is itself the finding: nothing "
                     "here can say that a backup has run. Mount the backup root (or point "
                     "`RSCHED_MIRROR` at it) and read `journalctl --user -u rsched-backup`")
    return Check(BACKUP_FRESHNESS, NOTE,
                 f"backup_state returned an unrecognised state {state!r}: {detail}")


def state_path_ownership(stats: list[PathStat], daemon_uid: int,
                         truncated: bool = False) -> Check:
    """Are the daemon's homes owned by the uid it writes as?

    One file the backup's user cannot read fails its whole home, and that home keeps no snapshot. A
    path that does not exist is a NOTE: a home appears once its feature has been used.
    """
    if daemon_uid < 0:
        return Check(STATE_PATH_OWNERSHIP, NOTE,
                     "the uid the daemon writes as could not be determined, so ownership was "
                     "not checked")
    wrong = [s for s in stats if s.exists and s.uid != daemon_uid]
    missing = [s for s in stats if not s.exists]
    if wrong:
        named = "; ".join(f"{s.path} is owned by uid {s.uid}" for s in wrong)
        return Check(STATE_PATH_OWNERSHIP, FAIL,
                     f"{named} — the daemon writes as uid {daemon_uid}. One file it cannot write, "
                     "or that the backup (running as that user) cannot read, fails its whole "
                     f"home and that home keeps no snapshot: `sudo chown -R {daemon_uid} …`")
    cut = (" — the walk stopped at its file cap, so this covers only what it reached"
           if truncated else "")
    if missing:
        named = ", ".join(s.path for s in missing)
        return Check(STATE_PATH_OWNERSHIP, NOTE,
                     f"{len(stats) - len(missing)} path(s) owned by uid {daemon_uid}; absent "
                     f"here: {named} (a home only exists once its feature has been used){cut}")
    if truncated:
        return Check(STATE_PATH_OWNERSHIP, NOTE,
                     f"the {len(stats)} path(s) reached are owned by uid {daemon_uid}{cut}")
    return Check(STATE_PATH_OWNERSHIP, PASS,
                 f"all {len(stats)} state path(s) are owned by uid {daemon_uid}, the uid the "
                 "daemon writes as")


def model_chain_depth(problems: list[str], routines: int, read: bool) -> Check:
    """Can the fleet's model roles fail over? `problems` names each role that cannot.

    Never a FAIL: whether a chain with nowhere to go is acceptable is a judgement about this
    instance's providers. `read` is False when the catalog was unreadable, which must not pass as a
    fleet without problems.
    """
    if not read:
        return Check(MODEL_CHAIN_DEPTH, NOTE,
                     "the model catalog could not be read, so no chain was checked — and a "
                     "chain check that reports zero problems because it saw zero models reads "
                     "exactly like a healthy fleet")
    if not problems:
        return Check(MODEL_CHAIN_DEPTH, PASS,
                     f"every model role across {routines} routine(s) has a fallback outside its "
                     "own failure domain")
    shown = "; ".join(problems[:3])
    more = f" (+{len(problems) - 3} more)" if len(problems) > 3 else ""
    return Check(MODEL_CHAIN_DEPTH, NOTE,
                 f"{len(problems)} role(s) across {routines} routine(s) cannot fail over: "
                 f"{shown}{more} — a provider failure of a few seconds ends such a run at its "
                 "first attempt. Whether to accept that is your choice, so the number is here to "
                 "be WATCHED: a count that moved since the last deploy is the news")


def exit_code(checks: list[Check]) -> int:
    """1 when any check FAILed — the operator must act — else 0. A NOTE never counts."""
    return 1 if any(c.verdict == FAIL for c in checks) else 0


def summary_line(checks: list[Check]) -> str:
    """The checklist in one line: the counts, and which checks to act on."""
    counts = [f"{sum(1 for c in checks if c.verdict == v)} {v}"
              for v in (PASS, NOTE, FAIL) if any(c.verdict == v for c in checks)]
    failed = [c.name for c in checks if c.verdict == FAIL]
    head = f"{len(checks)} checks: {' · '.join(counts)}"
    return f"{head} — ACT: {', '.join(failed)}" if failed else f"{head} — nothing to act on"


def record_row(ts: str, url: str, status: dict | None, checks: list[Check]) -> dict:
    """The row one checklist run appends to `RECORD_FILE`. Verdicts go in by name, so an old row
    stays readable when the checklist grows.
    """
    return {"ts": ts, "url": url,
            "version": str((status or {}).get("version") or ""),
            "build": str((status or {}).get("build") or ""),
            "verdicts": {c.name: c.verdict for c in checks},
            "details": {c.name: c.detail for c in checks},
            "summary": summary_line(checks), "exit": exit_code(checks)}
