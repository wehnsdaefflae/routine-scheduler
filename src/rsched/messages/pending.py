"""Queued proposals: what a run with no user in the loop files instead of creating a routine or
changing a lane, kept in `.control/pending-creations/` until the operator accepts or drops it.

A record is a PROPOSAL and nothing more: the web layer materializes it, so no run writes a
`routine.yaml`. `queue` is the one writer, and it keeps two rules for every filing path: a
record whose values the accept would refuse is never written (`pendingvocab`), and one ask has
one standing card (`identity`). The proposer learns the outcome from an ordinary inbox message
its next scheduled run drains — a queue that started runs would be a scheduler in disguise.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from rsched.core.ids import now_iso, run_ts
from rsched.core.paths import atomic_write_json, read_json

from . import inbox, pendingvocab

if TYPE_CHECKING:
    from rsched.config import RoutineConfig, ServerConfig

log = logging.getLogger("rsched.messages.pending")

PENDING_SUBDIR = Path(".control") / "pending-creations"

#: The `manage_lane` verbs a run may execute DIRECTLY, because they write nothing: a run that
#: cannot read the lane store cannot propose a correct change to it. Every other verb queues.
READ_ONLY_VERBS = frozenset({"list"})

#: What a refused filing says after the field-level sentence: the correction the asking run
#: can still act on this turn.
_REFILE = ("Nothing was queued. Correct the field and file it again this run, or — if it needs "
           "a decision only the operator can make — say so in your finish summary. A proposal "
           "carrying this value would reach his Decisions page as a card he can read and not "
           "take: the accept would refuse it and nothing would be created.")


class Refused(Exception):  # noqa: N818 — a refusal decision, not an error condition
    """A proposal's field values would not survive the accept, so `queue` wrote nothing.
    `reason` is the sentence the filing run reads.
    """

    def __init__(self, kind: str, why: str) -> None:
        super().__init__(f"{kind} proposal refused at filing — {why} {_REFILE}")
        self.kind, self.why = kind, why

    @property
    def reason(self) -> str:
        """The whole refusal: the offending field, the vocabulary, and what to do next."""
        return str(self)


class AlreadyMaterializingError(RuntimeError):
    """A second request to materialize a proposal the first request is still building."""

    def __init__(self, pid: str) -> None:
        super().__init__(pid)
        self.pid = pid


class FilingRun(Protocol):
    """What a filing observation reads off the run that proposes."""

    @property
    def server(self) -> ServerConfig: ...
    @property
    def routine(self) -> RoutineConfig: ...
    @property
    def run_id(self) -> str: ...


def pending_dir(routines_home: Path) -> Path:
    """Where this home's queued proposals live."""
    return routines_home / PENDING_SUBDIR


def new_id() -> str:
    """A fresh proposal id — also the record's file stem."""
    return f"pc-{run_ts()}-{uuid.uuid4().hex[:6]}"


def identity(kind: str, routine: str, fields: dict) -> tuple:
    """What makes two proposals THE SAME ask — the key a second one is folded on.

    Per kind, because what repeats differs: a `create_routine` on its SLUG (a reworded
    instruction is still the same routine), a `manage_lane` on the verb and the lane it names,
    a `library-drift` on the gap it reports, a recipe revision on its LINES (the same gap
    noticed again must fold, new reasoning must not), a `revise-routine` on proposer, target
    and lines (two routines may each read the same recipe differently), an `unowned-report` on
    the report, an `owed-obligation` on its routine, goal id and the run that took it on. Any
    other kind is one standing card per routine.
    """
    if kind == "create_routine":
        return (kind, str(fields.get("slug") or ""))
    if kind == "manage_lane":
        return (kind, routine, str(fields.get("verb") or ""),
                str(fields.get("target") or fields.get("name") or ""))
    if kind == "library-drift":
        return (kind, routine, str(fields.get("entity") or ""))
    if kind == "recipe-revision":
        return (kind, routine, "\n".join(str(x) for x in (fields.get("lines") or [])))
    if kind == "revise-routine":
        return (kind, routine, str(fields.get("target") or ""),
                "\n".join(str(x) for x in (fields.get("lines") or [])))
    return {"unowned-report": (kind, str(fields.get("report") or "")),
            "owed-obligation": (kind, routine, str(fields.get("id") or ""),
                                str(fields.get("from_run") or ""))}.get(kind, (kind, routine))


def find_equivalent(routines_home: Path, *, kind: str, routine: str,
                    fields: dict) -> dict | None:
    """The standing proposal this one would duplicate, or None."""
    key = identity(kind, routine, fields)
    return next((rec for rec in load_all(routines_home)
                 if identity(str(rec.get("kind") or ""), str(rec.get("routine") or ""),
                             rec.get("fields") or {}) == key), None)


def queue(server: ServerConfig, *, kind: str, routine: str, run_id: str, fields: dict,
          summary: str) -> dict:
    """Write one proposal and return its record. `fields` is stored verbatim, so what the
    operator approves on the page and what gets built cannot drift apart.

    Raises `Refused`, writing nothing, for a value the accept would refuse — judged HERE, in
    the writer, so no filing path can skip it. A proposal equivalent to a standing one
    (`identity`) is not queued twice: the standing record is returned, so the caller still
    gets an id that resolves on the Decisions page.
    """
    routines_home = server.routines_home
    if why := pendingvocab.problem(server, kind, fields):
        raise Refused(kind, why)
    if standing := find_equivalent(routines_home, kind=kind, routine=routine, fields=fields):
        log.info("pending: %s already has a standing %s (%s) — not queued twice",
                 routine, kind, standing["id"])
        return standing
    rec = {"id": new_id(), "kind": kind, "routine": routine, "run_id": run_id,
           "created_at": now_iso(), "summary": summary, "fields": fields}
    d = pending_dir(routines_home)
    d.mkdir(parents=True, exist_ok=True)
    atomic_write_json(d / f"{rec['id']}.json", rec)
    log.info("pending: %s queued %s (%s) as %s", routine, kind, summary, rec["id"])
    return rec


def load_all(routines_home: Path) -> list[dict]:
    """Every queued proposal, oldest first — the Decisions page's list."""
    d = pending_dir(routines_home)
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("pc-*.json")):
        rec = read_json(p)
        if isinstance(rec, dict) and rec.get("id"):
            out.append(rec)
    return out


def load(routines_home: Path, pid: str) -> dict | None:
    """One queued proposal by id, or None when it is not (or no longer) queued."""
    rec = read_json(pending_dir(routines_home) / f"{pid}.json")
    return rec if isinstance(rec, dict) and rec.get("id") else None


def drop(routines_home: Path, pid: str) -> bool:
    """Remove one proposal from the queue; False when it was not there."""
    path = pending_dir(routines_home) / f"{pid}.json"
    if not path.is_file():
        return False
    path.unlink()
    return True


_in_flight: set[str] = set()
_in_flight_lock = threading.Lock()


@contextmanager
def materializing(pid: str) -> Iterator[None]:
    """Hold a proposal while it is being built; a second builder of the same record raises
    `AlreadyMaterializingError`.

    Materializing may hold its request for minutes, the record is dropped only on success, and
    a re-click of a button that looks dead would otherwise start a second complete creation.
    In-process state, because the proposal store has one writer: one daemon's web layer.
    """
    with _in_flight_lock:
        if pid in _in_flight:
            raise AlreadyMaterializingError(pid)
        _in_flight.add(pid)
    try:
        yield
    finally:
        with _in_flight_lock:
            _in_flight.discard(pid)


def notify_proposer(server: ServerConfig, rec: dict, outcome: str) -> bool:
    """Tell the routine that queued this what the user decided — an inbox message its NEXT
    scheduled run drains. False when there is nobody to tell: the proposing routine is gone, or
    no RUN filed the record (the daemon files some ABOUT a routine, which never proposed them).
    """
    if not rec.get("run_id"):
        return False
    routine_dir = server.routines_home / str(rec.get("routine") or "")
    if not (routine_dir / "routine.yaml").is_file():
        return False
    # The stem is the proposal id, so a second decision on one proposal cannot queue a second
    # message about it.
    inbox.file_message(routine_dir,
                       f"[queued creation {outcome}] Your proposed "
                       f"{rec.get('kind')} — {rec.get('summary')} — was {outcome} by the "
                       "user on the Decisions page. Nothing else is pending from it.",
                       via="pending", name=f"pending-{rec['id']}")
    return True


# ---- what the filing run is told --------------------------------------------------------------

def _refused(refused: Refused, extra: dict) -> dict:
    """The refusal the filing run reads — the field named, the vocabulary, the correction."""
    return {"kind": refused.kind, "rejected": True, "queued": False,
            "reason": refused.reason, **extra}


def queued_routine_obs(ctx: FilingRun, fields: dict) -> dict:
    """File a run's routine proposal and return the observation it reads: queued, with what
    happens next, or refused with the field to correct.
    """
    proposal = (f"proposed: create routine {fields['slug']!r} from pattern "
                f"{fields['workflow']!r}")
    try:
        rec = queue(ctx.server, kind="create_routine", routine=ctx.routine.slug,
                    run_id=ctx.run_id, fields=fields,
                    summary=f"routine {fields['slug']!r} from pattern {fields['workflow']!r}")
    except Refused as refused:
        return _refused(refused, {"slug": fields.get("slug")})
    return {"kind": "create_routine", "slug": fields["slug"], "queued": True, "id": rec["id"],
            "proposal": proposal,
            "next": ("Nothing is created yet, and nothing will be until the user approves it — "
                     "you have no user in the loop, so this went to the Decisions page as a "
                     "proposal. Do NOT re-issue it: a second call queues a second proposal. "
                     "Your next run learns the outcome from a message in your inbox. Finish the "
                     "work that does not depend on this routine existing, and say in your "
                     "summary that the creation is awaiting approval.")}


def queued_lane_obs(ctx: FilingRun, action: dict, verb: str, proposal: str) -> dict:
    """File a run's lane proposal and return the observation it reads — the twin of the
    routine one. `proposal` is the caller's own one-line reading of the change.
    """
    fields = {k: action[k] for k in ("verb", "target", "name", "members",
                                     "on_failure", "cron", "paused") if k in action}
    fields["verb"] = verb
    try:
        rec = queue(ctx.server, kind="manage_lane", routine=ctx.routine.slug,
                    run_id=ctx.run_id, fields=fields, summary=proposal)
    except Refused as refused:
        return _refused(refused, {"verb": verb})
    return {"kind": "manage_lane", "verb": verb, "queued": True, "id": rec["id"],
            "proposal": proposal,
            "next": ("Nothing changed yet and nothing will until the user approves it — you "
                     "have no user in the loop, so this went to the Decisions page as a "
                     "proposal. Do NOT re-issue it: a second call queues a second proposal. "
                     "Your next run learns the outcome from a message in your inbox.")}
