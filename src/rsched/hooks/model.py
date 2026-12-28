"""The hook record, its field vocabularies and the addressee grammar.

A hook is five independent fields — trigger, addressee, payload, delivery, disposition — plus
provenance, and every mechanism on the stream is one configuration of them. Two rules live in
the vocabularies: the run tree is the only addressing scheme (`child:<label>`, `parent`; a run
reaches outside its own subtree only as `routine:<slug>`), and `hold_before_action` is the
only delivery that can change what runs. Reading is lenient: a row from a newer build keeps
its unknown values rather than failing the reader.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: WHAT MAKES A HOOK FIRE.
#: - `send`     — once, now: a report, an injection, a run-tree message, an observed item.
#: - `match`    — a pattern over something the run produced (`TRIGGER_KINDS`).
#: - `moment`   — a special turn of the run (`TURN_MOMENTS`). A reminder on one is written as
#:                a `match` whose kind is `turn:<moment>`, the spelling its store keeps.
#: - `schedule` — a time: a one-shot, whose spool stays what the daemon fires from.
TRIGGERS = ("send", "match", "moment", "schedule")

#: The special turns: `first` (a run's opening turn), `finish`, `question` (an ask_user),
#: `answer` (a user reply arriving), `error` (an observation reporting failure).
TURN_MOMENTS = ("first", "finish", "question", "answer", "error")

#: What a `match` trigger is tested AGAINST. `action` is the default: the canonical one-line
#: rendering of an action, tested BEFORE it executes, so a match can still prevent the
#: consequence. The others describe what already happened and inform at no turn cost:
#: `result` is the observation that came back, `prose` the turn's own `say`, `turn:*` the
#: `TURN_MOMENTS`. A record whose kind is unreadable reads as `action`.
TRIGGER_KINDS = ("action", "result", "prose", *(f"turn:{m}" for m in TURN_MOMENTS))
DEFAULT_TRIGGER_KIND = "action"

#: The kinds tested before the action runs, so they can HOLD it — the complete list of ways a
#: hook can change control flow.
HOLDING_KINDS = ("action",)

#: WHO A HOOK IS FOR. `routine:<slug>` reaches that routine's next run, `run:<run_id>` a live
#: run, `child:<label>` and `parent` address the run tree, `operator` is the Decisions page,
#: `triage` is "I cannot name the owner", `self` a routine's own future runs.
ADDRESSEE_KINDS = ("routine", "run", "child", "parent", "operator", "triage", "self")

#: WHEN IT ARRIVES. `next_prompt`: the addressee's next run reads it. `turn_boundary`: it
#: rides a live run's turn boundary. `hold_before_action`: the action is held and the model
#: decides again. `decisions_page`: it becomes a question for the operator. `fire`: it starts
#: the addressed routine's run.
#: Held at the WRITERS, not in `from_record`, which keeps a value a newer build wrote
#: (`tests/policy/test_declared_vocabularies.py`).
DELIVERIES = ("next_prompt", "turn_boundary", "hold_before_action", "decisions_page", "fire")

#: WHAT WAS DECIDED ABOUT IT. A message is `open` until something makes it `settled`. A held
#: hook is disposed of by its TARGET, never its sender: `keep` (nothing decided), `mute`
#: (run-scoped), `remove` (deleted, and remembered so it cannot be set again). `dead` is a
#: curator retiring a row in another routine's store with its tally kept.
DISPOSITIONS = ("open", "settled", "keep", "mute", "remove", "dead")
DEFAULT_DISPOSITION = "keep"

#: Which mechanism wrote the row.
SOURCES = ("report", "reminder", "injection", "runtree", "item", "schedule_once")


def addressee(kind: str, name: str = "") -> str:
    """The addressee as one string — `routine:self-audit`, `run:<run_id>`, `parent`.
    A kind that takes no name renders bare. The ONE spelling: the addressee is the only part
    of a hook another run has to parse.
    """
    kind = str(kind or "").strip()
    name = str(name or "").strip()
    if kind not in ADDRESSEE_KINDS:
        raise ValueError(f"unknown hook addressee kind {kind!r} — one of {list(ADDRESSEE_KINDS)}")
    return f"{kind}:{name}" if name else kind


def split_addressee(address: str) -> tuple[str, str]:
    """The inverse of `addressee()` — `("routine", "self-audit")`, `("parent", "")`. An unknown
    kind reads as `("", address)` rather than raising: a reader must survive a row written by
    a newer build.
    """
    address = str(address or "").strip()
    kind, _, name = address.partition(":")
    return (kind, name) if kind in ADDRESSEE_KINDS else ("", address)


@dataclass(frozen=True)
class Hook:
    """One hook as the stream holds it: the five fields, plus who made it and when. Frozen: a
    row read out of the stream is evidence, and no reader may edit it in place.
    """

    id: str
    trigger: dict = field(default_factory=dict)
    addressee: str = ""
    payload: dict = field(default_factory=dict)
    delivery: str = ""
    disposition: str = DEFAULT_DISPOSITION
    origin: dict = field(default_factory=dict)
    source: str = ""
    ts: str = ""

    def as_record(self) -> dict:
        """The on-disk row: provenance, the five fields, then the origin."""
        return {"id": self.id, "ts": self.ts, "source": self.source,
                "trigger": dict(self.trigger), "addressee": self.addressee,
                "payload": dict(self.payload), "delivery": self.delivery,
                "disposition": self.disposition, "origin": dict(self.origin)}

    def holds(self) -> bool:
        """Can this hook change what runs? True only for `hold_before_action`."""
        return self.delivery == "hold_before_action"


def from_record(row: dict) -> Hook:
    """A `Hook` from one stored row, leniently: an unknown trigger kind, delivery or
    disposition is kept as written, so an append-only stream stays readable across builds.
    """
    row = row if isinstance(row, dict) else {}
    return Hook(id=str(row.get("id") or ""),
                trigger=dict(row.get("trigger") or {}),
                addressee=str(row.get("addressee") or ""),
                payload=dict(row.get("payload") or {}),
                delivery=str(row.get("delivery") or ""),
                disposition=str(row.get("disposition") or DEFAULT_DISPOSITION),
                origin=dict(row.get("origin") or {}),
                source=str(row.get("source") or ""),
                ts=str(row.get("ts") or ""))
