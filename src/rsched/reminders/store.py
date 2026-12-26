"""What a reminder IS, and a routine's OWN store of them: `<routine>/state/reminders.json`.

A reminder is a pattern, the KIND of moment it is tested against, the caution a match is worth,
and one routine's outcome tally about it. The local file holds the routine's own reminders, the
hooks other routines set on it, what it refused, which rows a curator retired, and its tally
about every reminder — a curated one's too (`curated.py`), so the library takes no commit per
fire. Every reader here is lenient: a hand-broken store reads as less, and never stops a run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

import regex as regex_engine

from rsched.core.paths import atomic_write_json, read_json
from rsched.hooks.model import (
    DEFAULT_DISPOSITION,
    DEFAULT_TRIGGER_KIND,
    HOLDING_KINDS,
    TRIGGER_KINDS,
)

LOCAL_FILE = "reminders.json"       # under <routine>/state/
SCOPES = ("local", "global")
#: What a reminder WATCHES, under the names this store's callers know: the hook record's own
#: tuples, so there is one vocabulary (`hooks.model.TRIGGER_KINDS` says what each is tested on).
KINDS = TRIGGER_KINDS
DEFAULT_KIND = DEFAULT_TRIGGER_KIND
MUTE = "mute"
#: What the HOLDER of a foreign hook may decide, met on every fire: `keep` (nothing decided),
#: `mute` (silent for the rest of the run that muted it), `remove` (deleted and remembered).
DISPOSITIONS = (DEFAULT_DISPOSITION, MUTE, "remove")
#: How far a curated reminder reaches: `universal` holds every routine whose action matches,
#: `listed` only the routines whose settings name it (`shared_reminders`).
REACHES = ("universal", "listed")
#: The four-way outcome label. `fires` is the denominator; `fires - Σlabels` is how many holds
#: the model left unlabelled.
LABELS = ("could_not", "would_have", "did", "didnt")
STAT_FIELDS = ("fires", *LABELS)
#: How the labels are put to the model — one wording for the hold and for the unlabelled-fire
#: nudge, because a label picked wrongly is worse evidence than no label.
LABEL_HELP = ("The labels: could_not (the consequence was impossible for THIS action — the "
              "pattern is too broad) · would_have (it was on track and you are now avoiding "
              "it) · did (you went ahead and it happened) · didnt (you went ahead and nothing "
              "bad happened). Without them the pattern cannot be tuned and the reminder "
              "cannot earn its turns.")

#: A reminder id becomes a FILENAME in the library store, so it is validated wherever one
#: arrives from outside this module: the library is a multi-writer git repo.
ID_RE = re.compile(r"^rem-[A-Za-z0-9][A-Za-z0-9-]{0,63}$")

#: A runaway backstop on the local store, not a quota: every live reminder is tested against
#: every action, so an unbounded store would tax every turn of every run.
MAX_LOCAL = 40
#: How many fires before a reminder's own tally is evidence about its pattern rather than noise.
PRUNE_MIN_FIRES = 5

#: The match target is truncated before matching — far above any real action string.
MATCH_TARGET_CHARS = 2_000
#: The longest one pattern may spend on one target: a bounded subject does not bound the time,
#: and a pattern that backtracks catastrophically would stall every action's hold check. The
#: clock is this process's CPU time, so a busy box costs no pattern its match.
MATCH_TIMEOUT_S = 0.05

#: The local file's key for the dead-row annotations (`dead.py`), beside `reminders`, `refused`
#: and `global_stats`; and what one annotation carries.
DEAD_KEY = "dead"
DEAD_FIELDS = ("by", "at", "reason")


class ReminderWriteError(Exception):
    """A cross-routine hook write the target's store refuses. Carries the reason as its text."""


class ReminderCapError(ReminderWriteError):
    """The target already holds MAX_LOCAL reminders — the cap is about ITS turns."""


class ReminderDuplicateError(ReminderWriteError):
    """The target already holds this (regex, kind) — revise it instead of stacking a second."""


class ReminderRefusedError(ReminderWriteError):
    """The target REMOVED this hook before: its disposition stands over its owner's wish."""


@dataclass(frozen=True)
class Reminder:
    """One reminder as the engine reads it: the definition plus THIS routine's tally."""

    id: str
    regex: str
    description: str
    scope: str
    created_run: str
    stats: dict
    reach: str = ""          # a curated reminder's REACHES entry; "" for a local one
    kind: str = DEFAULT_KIND
    #: The routine that SET this hook; "" means the holder's own. A foreign hook is the
    #: holder's to dispose of (DISPOSITIONS).
    owner: str = ""
    #: What the holder decided about it, the last time it met one of its fires.
    disposition: str = DEFAULT_DISPOSITION
    muted_run: str = ""      # the run a `mute` was applied in

    def matches(self, target: str) -> bool:
        """Does this pattern SEARCH `target`? The caller picks the target its kind names. False
        for a pattern that no longer compiles and for one that runs past `MATCH_TIMEOUT_S`.
        """
        try:
            return bool(regex_engine.search(self.regex, target[:MATCH_TARGET_CHARS],
                                            timeout=MATCH_TIMEOUT_S))
        except (regex_engine.error, TimeoutError):
            return False

    def as_record(self) -> dict:
        return {"id": self.id, "regex": self.regex, "description": self.description,
                "scope": self.scope, "created_run": self.created_run, "stats": dict(self.stats),
                "reach": self.reach, "kind": self.kind, "owner": self.owner,
                "disposition": self.disposition, "muted_run": self.muted_run}

    @property
    def holds(self) -> bool:
        """Is this reminder's moment BEFORE the action runs? (only then can it be held)"""
        return self.kind in HOLDING_KINDS

    @property
    def foreign(self) -> bool:
        """Was this hook set by ANOTHER routine? (then its fires carry the disposition choice)"""
        return bool(self.owner)

    def muted_in(self, run_id: str) -> bool:
        """Is this hook's mute in force for `run_id`? Only in the run that muted it: a mute
        stamped with another run, or with none, has expired — so nothing has to clear it at run
        end, and a killed run cannot leave a hook silenced for good.
        """
        return bool(run_id) and self.disposition == MUTE and self.muted_run == run_id


def looks_too_broad(stats: dict) -> bool:
    """Does this tally say the pattern fires where its consequence cannot apply? `could_not`
    is the one label that indicts the pattern, so the test is its plurality over enough fires,
    never a majority over all four. It decides nothing: it selects which holds show the model
    its own evidence.
    """
    fires = int(stats.get("fires") or 0)
    if fires < PRUNE_MIN_FIRES:
        return False
    could_not = int(stats.get("could_not") or 0)
    return could_not > max(int(stats.get(lbl) or 0) for lbl in LABELS if lbl != "could_not")


def blank_stats() -> dict:
    return dict.fromkeys(STAT_FIELDS, 0)


def read_stats(raw: object) -> dict:
    """A stored tally with every stat field present — 0 for whatever a hand edit left that is
    not a count.
    """
    got = raw if isinstance(raw, dict) else {}
    stats = blank_stats()
    for field in STAT_FIELDS:
        try:
            stats[field] = int(got.get(field) or 0)
        except (TypeError, ValueError):
            stats[field] = 0
    return stats


def is_reminder_id(rid: object) -> bool:
    """Is this a reminder id safe to use as a filename? (see ID_RE)"""
    return isinstance(rid, str) and bool(ID_RE.match(rid))


def read_kind(raw: object) -> str:
    """The kind a stored record means — `action` for anything unreadable. The write gate
    (`checks.kind_problem`) is where an unknown kind is refused.
    """
    return raw if isinstance(raw, str) and raw in KINDS else DEFAULT_KIND


def read_disposition(raw: object) -> str:
    """The disposition a stored record means — `keep` for anything unreadable, the one value
    that changes nothing: a corrupted field can neither silence a hook nor resurrect one.
    """
    return raw if isinstance(raw, str) and raw in DISPOSITIONS else DEFAULT_DISPOSITION


def new_id(run_ts: str, taken: set[str]) -> str:
    """`rem-<run-ts>-<n>`, unique against every id `taken` reserves (`reserved_ids`)."""
    n = 1
    while f"rem-{run_ts}-{n}" in taken:
        n += 1
    return f"rem-{run_ts}-{n}"


def matching(reminders: list[Reminder], target: str,
             kind: str = DEFAULT_KIND) -> list[Reminder]:
    """Every reminder of THAT kind whose pattern fires on that target. The kind is the caller's
    statement of which moment this is, so a pattern is never tested against another subject.
    """
    return [r for r in reminders if r.kind == kind and r.matches(target)]


def find(reminders: list[Reminder], rid: str) -> Reminder | None:
    return next((r for r in reminders if r.id == rid), None)


def local_path(routine_dir: Path) -> Path:
    return Path(routine_dir) / "state" / LOCAL_FILE


def load_local(routine_dir: Path) -> tuple[list[Reminder], dict[str, dict]]:
    """This routine's own reminders, plus its tally about curated ones."""
    raw = read_json(local_path(routine_dir), {})
    if not isinstance(raw, dict):
        return [], {}
    records = raw.get("reminders")
    out = []
    for rec in records if isinstance(records, list) else []:
        if not isinstance(rec, dict) or not rec.get("id") or not rec.get("regex"):
            continue
        out.append(Reminder(id=str(rec["id"]), regex=str(rec["regex"]),
                            description=str(rec.get("description") or ""), scope="local",
                            created_run=str(rec.get("created_run") or ""),
                            stats=read_stats(rec.get("stats")), kind=read_kind(rec.get("kind")),
                            owner=str(rec.get("owner") or ""),
                            muted_run=str(rec.get("muted_run") or ""),
                            disposition=read_disposition(rec.get("disposition"))))
    tallies = raw.get("global_stats")
    gstats = {str(k): read_stats(v)
              for k, v in (tallies if isinstance(tallies, dict) else {}).items()
              if isinstance(v, dict)}
    return out, gstats


def load_refused(routine_dir: Path) -> list[dict]:
    """The (owner, regex, kind) triples this routine has REMOVED a foreign hook for — the
    memory that makes its disposition outlast the run it was made in.
    """
    raw = read_json(local_path(routine_dir), {})
    rows = raw.get("refused") if isinstance(raw, dict) else None
    return [{"owner": str(row.get("owner") or ""), "regex": str(row["regex"]),
             "kind": read_kind(row.get("kind"))}
            for row in rows or [] if isinstance(row, dict) and row.get("regex")]


def read_dead(routine_dir: Path) -> dict[str, dict]:
    """Every dead-row annotation in that routine's store, by reminder id. A marker with no
    `reason` is not read: the reason is the annotation's substance.
    """
    raw = read_json(local_path(routine_dir), {})
    marks = raw.get(DEAD_KEY) if isinstance(raw, dict) else None
    out: dict[str, dict] = {}
    for rid, mark in (marks if isinstance(marks, dict) else {}).items():
        if isinstance(mark, dict) and str(mark.get("reason") or "").strip():
            out[str(rid)] = {f: str(mark.get(f) or "") for f in DEAD_FIELDS}
    return out


def reserved_ids(routine_dir: Path, live_ids: set[str] | None = None) -> set[str]:
    """Every id this routine has ever NAMED, which is what bounds allocation: the caller's
    live ones, every row on disk, and every id an annotation retired. An id read as free
    because its row no longer fires would hand a new reminder the old one's annotation.
    """
    taken = set(live_ids or set()) | set(read_dead(routine_dir))
    try:
        stored, _gstats = load_local(routine_dir)
    except OSError:
        return taken
    return taken | {r.id for r in stored}


def save_local(routine_dir: Path, reminders: list[Reminder],
               global_stats: dict[str, dict], refused: list[dict] | None = None) -> None:
    """Rewrite this routine's local store from `reminders`. What the caller did not hand over
    is carried from disk, never dropped: the refusal ledger (when `refused` is None) and the
    dead-row annotations — losing either would bring back a hook somebody retired.
    """
    rows = load_refused(routine_dir) if refused is None else refused
    dead = read_dead(routine_dir)
    atomic_write_json(local_path(routine_dir), {
        "reminders": [{k: v for k, v in r.as_record().items() if k != "scope"}
                      for r in reminders if r.scope == "local"],
        "refused": rows, **({DEAD_KEY: dead} if dead else {}),
        "global_stats": {k: read_stats(v) for k, v in sorted(global_stats.items())}})


def set_for(target_dir: Path, *, regex: str, description: str, kind: str, owner: str,
            run_ts: str) -> Reminder:
    """Write a hook into ANOTHER routine's local store and return it; the target meets it on
    its next run and may dispose of it (`dispose`).

    Raises a `ReminderWriteError` subclass for each refusal, all three about the target: a
    pattern it already removed for this owner, its local cap, and a live (regex, kind) duplicate.
    """
    live, gstats = load_local(target_dir)
    refused = load_refused(target_dir)
    kind = read_kind(kind)
    if any(r["owner"] == owner and r["regex"] == regex and r["kind"] == kind for r in refused):
        raise ReminderRefusedError(
            f"{target_dir.name} removed that hook before — its disposition stands; raise it with "
            "the routine instead of setting it again")
    if len(live) >= MAX_LOCAL:
        raise ReminderCapError(
            f"{target_dir.name} already holds {MAX_LOCAL} local reminders, its cap — the cap is "
            "about that routine's turns, so nothing may be added over it")
    if any(r.regex == regex and r.kind == kind for r in live):
        raise ReminderDuplicateError(
            f"{target_dir.name} already holds a {kind} reminder with that exact pattern — revise "
            "it instead of stacking a second one that fires on the same moments")
    rid = new_id(run_ts, reserved_ids(target_dir, {r.id for r in live}))
    hook = Reminder(id=rid, regex=regex, description=description, scope="local",
                    created_run=run_ts, stats=blank_stats(), kind=kind, owner=owner)
    save_local(target_dir, [*live, hook], gstats, refused)
    return hook


def dispose(routine_dir: Path, rid: str, disposition: str, run_id: str = "") -> str:
    """Apply the holder's decision about a hook it holds and return the disposition applied —
    "" when the id names nothing this routine holds.

    `keep` and `mute` are recorded on the row, a mute stamped with `run_id` (`muted_in`) and a
    `keep` clearing that stamp. `remove` deletes the row and, for a foreign hook, remembers its
    (owner, regex, kind) in the refusal ledger.
    """
    disposition = disposition if disposition in DISPOSITIONS else DEFAULT_DISPOSITION
    live, gstats = load_local(routine_dir)
    refused = load_refused(routine_dir)
    target = find(live, rid)
    if target is None:
        return ""
    if disposition == "remove":
        row = {"owner": target.owner, "regex": target.regex, "kind": target.kind}
        if target.foreign and row not in refused:
            refused = [*refused, row]
        save_local(routine_dir, [r for r in live if r.id != rid], gstats, refused)
        return disposition
    updated = replace(target, disposition=disposition,
                      muted_run=run_id if disposition == MUTE else "")
    save_local(routine_dir, [updated if r.id == rid else r for r in live], gstats, refused)
    return disposition


def record(routine_dir: Path, reminder: Reminder, field: str) -> dict:
    """Increment one tally field (`fires` or a LABEL) and return the tally AFTER it.

    The ONLY writer of a tally, and it works off DISK, never off the caller's copy: one
    routine is one writer and a run takes one turn at a time. Best-effort — a failed tally
    never fails the turn that produced it, and returns the tally the caller already had.
    """
    if field not in STAT_FIELDS:
        return dict(reminder.stats)
    try:
        local, gstats = load_local(routine_dir)
        if reminder.scope == "global":
            stats = gstats.setdefault(reminder.id, blank_stats())
            stats[field] = int(stats.get(field) or 0) + 1
        else:
            found: dict | None = None
            rebuilt = []
            for r in local:
                if r.id == reminder.id:
                    found = {**r.stats, field: int(r.stats.get(field) or 0) + 1}
                    r = replace(r, stats=found)
                rebuilt.append(r)
            if found is None:      # gone from disk (deleted by an earlier op this run)
                return dict(reminder.stats)
            local, stats = rebuilt, found
        save_local(routine_dir, local, gstats)
    except (OSError, ValueError):
        return dict(reminder.stats)
    return dict(stats)
