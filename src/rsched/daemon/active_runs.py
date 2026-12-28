"""The runs the daemon has live: the record of one, how it is keyed, and how it is looked up.

A live run is identified by its HOME and its slug. The three homes (`registry.HOME_KINDS`) are
independent namespaces, so a routine, a conversation and a background task may share a slug and
are still three runs. The run id is not a key either: each home claims its run dirs on its own,
so one `slug:run-ts` can name a run in two of them. What a run is doing is read from its
status.json, which answers for a run still queued as well as for one with a process.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core.ids import now_iso
from rsched.core.paths import directly_under, read_json

#: The home of a dir under none of the three (a CLI run, a hand-built config): a routine.
DEFAULT_HOME = "routines"

#: The state of a live run that has written no legible status.json yet.
UNKNOWN = "unknown"


@dataclass
class ActiveRun:
    """One run the daemon owns: queued for a slot, running as a subprocess, or parked on a
    person — a parked run gives its slot back (`holds_slot`).
    """

    slug: str
    run_id: str
    run_ts: str
    run_dir: Path
    home: str = DEFAULT_HOME  # "routines" | "conversations" | "background"
    proc: asyncio.subprocess.Process | None = None  # None while queued for a slot
    holds_slot: bool = False
    sem: asyncio.Semaphore | None = None  # the slot pool this run draws from
    cancelled: bool = False   # aborted while still queued: the supervisor spawns nothing
    # Aborted while running. The kill may leave no engine finish, and the reap then has to file
    # a deliberate cancel rather than a crash.
    user_cancel: bool = False
    # Why the daemon ended this run itself (`watches/stuck`), "" while it did not: the run's
    # ending in words, and what keeps the reap from taking the kill for the kernel's.
    stalled: str = ""

    @property
    def background(self) -> bool:
        """A detached task. Derived from the home, so the two can never disagree."""
        return self.home == "background"


#: Every live run, by `(home, slug)`.
ActiveMap = dict[tuple[str, str], ActiveRun]


def home_of(server: ServerConfig, routine_dir: Path | str) -> str:
    """Which home a run of `routine_dir` lives in: "routines", "conversations" or "background".

    Told by the directory, never by `cfg.kind`: a detached task's routine.yaml carries no kind.
    """
    homes = {"conversations": getattr(server, "conversations_home", None),
             "background": getattr(server, "background_home", None)}
    return next((kind for kind, home in homes.items() if directly_under(routine_dir, home)),
                DEFAULT_HOME)


def find(active: ActiveMap, run_id: str, home: str = "") -> ActiveRun | None:
    """The live run `run_id` names, or None. Without `home`, an id two homes answer to is None
    too: aborting the wrong run is worse than refusing to abort.
    """
    hits = [run for run in active.values()
            if run.run_id == run_id and (not home or run.home == home)]
    return hits[0] if len(hits) == 1 else None


def run_state(run: ActiveRun) -> str:
    """The state this run's status.json last recorded."""
    st = read_json(run.run_dir / "status.json")
    return str(st.get("state") or UNKNOWN) if isinstance(st, dict) else UNKNOWN


def states(active: Iterable[ActiveRun]) -> list[str]:
    """The state of each live run — what a pending restart waits on.

    Background tasks count: no deployment lets one outlive the daemon, so a restart that ignored
    them would kill them. Their own budget bounds the wait, and they never park on a person.
    """
    return [run_state(run) for run in active]


def status_fields(active: Mapping[tuple[str, str], ActiveRun]) -> dict[str, dict[str, str]]:
    """The two maps `/api/status` publishes about live runs — run id and state — both keyed
    `home/slug`, so a reader joins them without parsing anything.
    """
    return {"active_runs": {f"{h}/{s}": r.run_id for (h, s), r in active.items()},
            "active_run_states": {f"{h}/{s}": run_state(r) for (h, s), r in active.items()}}


def queued_status(run_id: str, ts: str, prior: object = None) -> dict:
    """The status.json of a run that is armed and has no engine yet.

    `prior` is the status a RESUMED run's dir still holds. It is carried forward because the
    resumed engine reseeds its cumulative counters from this file: a fresh one would lose what
    the earlier leg counted.
    """
    status = dict(prior) if isinstance(prior, dict) else {}
    status.update({"run_id": run_id, "state": "queued", "started": ts,
                   "updated": now_iso(), "turn": 0, "question": None,
                   "usage": {"in": 0, "out": 0}})
    return status
