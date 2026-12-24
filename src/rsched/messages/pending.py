"""Queued creation — what a SCHEDULED run does instead of creating a routine or a lane (F328).

`create_routine` and `manage_lane` are restricted to root conversations because a scheduled run
has no user in the loop to design with. The restriction is right; the consequence was wrong.
routine-improver reached a run holding a FULLY DESIGNED, user-approved routine plus the lane it
belonged in — all five gate questions already answered — and could not materialize any of it, so
the design had to be hand-carried back to the operator to paste in (R353).

The missing piece was never permission. It is a QUEUE. D92's preview→confirm already built the
exact shape for conversations: store a DRAFT, let the user confirm it later. A scheduled run gets
the same flow with a longer gap between the two halves — it writes a pending record here and its
run ends; the Decisions page shows what would be created; one click materializes it through the
SAME `workflows.scaffold` / `rsched.fleet.lanes` path everything else uses, or discards it.

Two invariants this module exists to keep:

1. **The engine still never writes routine.yaml.** A pending record is a proposal in
   `.control/pending-creations/`, nothing more. The WEB layer materializes, exactly as it already
   applies forever-grants — one config writer, unchanged.
2. **The queuing run learns the outcome the ordinary way.** When the user acts, a message lands in
   the proposing routine's `inbox/`, drained by its next scheduled run. Nothing wakes anything: a
   creation is not urgent, and a queue that started runs would be a scheduler in disguise.

And one the queue keeps for every kind: **one standing proposal per ask** (`identity`). A
proposal outlives the run that made it by design — the operator may be away for days — so a
scheduled routine re-proposing on its next fire is the NORMAL case, not a malfunction, and
without this the operator comes back to three identical cards of which two can only 409. Two
kinds dedupe by hand before they queued (a met goal is sticky; a drift gap is one record per
gap, not one per commit) and two did not, which is the same rule written twice and forgotten
twice. It lives at the write instead.

Ungated on purpose, like `report`: writing a proposal no one has approved creates nothing and
reaches no one but the operator's own Decisions page. The approval IS the gate, and it is a human.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.core.ids import now_iso, run_ts
from rsched.core.paths import atomic_write_json, read_json

if TYPE_CHECKING:
    from rsched.config import ServerConfig

log = logging.getLogger("rsched.messages.pending")

PENDING_SUBDIR = Path(".control") / "pending-creations"

# manage_lane verbs a scheduled run may run DIRECTLY: `list` writes nothing; a run that
# cannot read the lane store cannot propose a correct update to it. Every mutating verb queues.
READ_ONLY_VERBS = frozenset({"list"})


def pending_dir(routines_home: Path) -> Path:
    return routines_home / PENDING_SUBDIR


def new_id() -> str:
    return f"pc-{run_ts()}-{uuid.uuid4().hex[:6]}"


def identity(kind: str, routine: str, fields: dict) -> tuple:
    """What makes two proposals THE SAME ask — the key a second one is refused on.

    Per kind, because what repeats differs: a `create_routine` repeats on its SLUG (the
    instruction may be reworded on the second attempt and it is still the same routine), a
    `manage_lane` on the verb and the lane it names, a `library-drift` on the gap it reports
    (a later commit re-reports the same gap), and a `goal-reached` on the routine alone —
    a met goal is sticky, so every later run would file an identical retirement.
    """
    if kind == "create_routine":
        return (kind, str(fields.get("slug") or ""))
    if kind == "manage_lane":
        return (kind, routine, str(fields.get("verb") or ""),
                str(fields.get("target") or fields.get("name") or ""))
    if kind == "library-drift":
        return (kind, routine, str(fields.get("entity") or ""))
    if kind == "recipe-revision":     # D200: one standing card per set of REVISIONS proposed
        # Not `(kind, routine)` like the default: a routine is asked for its recipe revisions
        # at EVERY finish, so the same gap noticed again must dedupe (that is the repeat this
        # rule exists for) while genuinely new reasoning from a later run must not be folded
        # into a standing card and lost — the lines ARE the ask.
        return (kind, routine, "\n".join(str(x) for x in (fields.get("lines") or [])))
    if kind == "revise-routine":      # D198: one standing revision per proposer × target —
        # the lines are the ask (recipe-revision's reason), but the TARGET is in the key too:
        # two routines may each see something different in the same recipe, and folding one
        # into the other's card would lose a reading nobody else made.
        return (kind, routine, str(fields.get("target") or ""),
                "\n".join(str(x) for x in (fields.get("lines") or [])))
    # One standing decision per report nobody owns, and per obligation waiting on the operator
    # (its routine, goal id and the run that took it on — goal ids are per-run counters).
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
    """Write one pending creation and return the record. `fields` is the action's own fields,
    stored verbatim — the materializer reads exactly what the run proposed, so what the operator
    approves on the page and what gets built cannot drift apart.

    Every record is JUDGED against the live vocabulary first (`pendingvocab`), and a value the
    accept would refuse raises `pendingvocab.Refused` instead of being written. The judge is
    HERE rather than in the filing paths (D229 part 2) for the reason F610 itself taught about
    the settings writer: a check living in each caller guards the callers that exist, so a
    filing path added later writes an unjudged record and the refusal lands on the operator's
    accept click. It takes the server, not just the home, because the vocabulary it answers to
    is live — the library on disk and the registry.

    A proposal equivalent to one already standing (`identity`) is NOT queued a second time: the
    record that is already on the Decisions page is returned instead, so the caller still gets
    an id that resolves there and the operator still has exactly one card to decide.
    """
    from . import pendingvocab

    routines_home = server.routines_home
    if why := pendingvocab.problem(server, kind, fields):
        raise pendingvocab.Refused(kind, why)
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
    """Every queued creation, oldest first — the Decisions page's list."""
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
    rec = read_json(pending_dir(routines_home) / f"{pid}.json")
    return rec if isinstance(rec, dict) and rec.get("id") else None


class AlreadyMaterializingError(RuntimeError):
    """A second request to materialize a proposal the first request is still building."""

    def __init__(self, pid: str) -> None:
        super().__init__(pid)
        self.pid = pid


_in_flight: set[str] = set()
_in_flight_lock = threading.Lock()


@contextmanager
def materializing(pid: str) -> Iterator[None]:
    """Hold a proposal while it is being built, refusing a second builder of the same record.

    `identity` keeps one standing proposal per ask; this keeps one BUILDER per standing
    proposal, which is the same invariant over a request instead of over a queue. Materializing
    a `create_routine` asks the system model to write the routine's description, and that call
    may hold the request for minutes — far longer than a browser waits before reporting the
    fetch as failed. The record is dropped only on success and the slug directory appears only
    at the very end, so every duplicate-proof a materializer has already passed when the model
    is reached: without this, each re-click of a button that looks dead starts another complete
    creation of one proposal, racing the first through one `scaffold`.

    In-process state, because the proposal store has one writer: the web layer of one daemon.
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


def drop(routines_home: Path, pid: str) -> bool:
    path = pending_dir(routines_home) / f"{pid}.json"
    if not path.is_file():
        return False
    path.unlink()
    return True


def notify_proposer(server: ServerConfig, rec: dict, outcome: str) -> bool:
    """Tell the routine that queued this what the user decided — an ordinary inbox message its
    NEXT scheduled run drains. Returns False when the proposing routine is gone (a proposal can
    outlive its author; that is not an error, it just has nobody to tell).
    """
    # A record no RUN queued has no proposer to tell. `library-drift`
    # (daemon/watches/library_watch.py) is filed BY the daemon ABOUT a routine, so its `routine` is
    # the victim, not the author — messaging it "your proposal was discarded" would be a message
    # about something it never did.
    if not rec.get("run_id"):
        return False
    routine_dir = server.routines_home / str(rec.get("routine") or "")
    if not (routine_dir / "routine.yaml").is_file():
        return False
    # Through the ONE writer of the msg-* shape (engine/inbox); the stem is the proposal id,
    # so a second decision on one proposal cannot queue a second message about it.
    from . import inbox

    inbox.file_message(routine_dir,
                       f"[queued creation {outcome}] Your proposed "
                       f"{rec.get('kind')} — {rec.get('summary')} — was {outcome} by the "
                       "user on the Decisions page. Nothing else is pending from it.",
                       via="pending", name=f"pending-{rec['id']}")
    return True
