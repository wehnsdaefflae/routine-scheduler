"""Who would READ what is sent to a routine — and, when nobody would, where to send it instead.

A routine that starts no run (switched off, or retired by its finish line) reads neither a
report in its inbox nor a note in a shared store, so both channels refuse at the moment of
SENDING, while the sender still holds the context to redirect. Every refusal carries
SUGGESTIONS, best first: the routine that carries the target as a JOB, its lane-mates, the
routines sharing a store with it, then those sharing a tag. Every suggestion is a routine that
reads; none at all is an honest answer, and triage is named by every refusal.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rsched.config import ServerConfig
from rsched.fleet import jobs, lanes, sharedstores

from . import registry

#: How many suggestions a refusal carries — enough to choose between, short enough to read.
LIMIT = 6


@dataclass(frozen=True)
class Suggestion:
    """One routine that would read the message, and why it is offered."""

    slug: str
    why: str
    job: str = ""           # the job inside `slug` that carries the work, when one does

    def as_dict(self) -> dict:
        """The suggestion as an observation carries it; `job` is absent rather than empty."""
        return {"slug": self.slug, "why": self.why, **({"job": self.job} if self.job else {})}


def reads(info: registry.RoutineInfo) -> bool:
    """Whether a message sent to this routine will be read: it starts runs — or it is off only
    because its routine.yaml could not be READ (the registry substitutes a disabled config and
    says so in `problems`). A report about a config that no longer parses is exactly the one
    somebody needs to file, so refusing it would silence the one channel that can fix it.
    """
    return info.fireable or any("unloadable routine.yaml" in p for p in info.problems)


def fires_on_its_own(info: registry.RoutineInfo, *, lane: dict | None = None,
                     one_shot: bool = False) -> bool:
    """Whether anything STARTS a run of this routine without a person clicking Run now.

    `reads` asks whether a run of this routine would read what is filed — this asks the finer
    question beneath it: whether one ever begins by itself. A routine that is enabled and
    unretired passes `reads` and may still start nothing, because `fireable` is `enabled and
    not retired` and knows no clock. Every fire path is counted: an event trigger, an armed
    one-shot, the routine's own cron, and the chain of a lane that has one — a lane's cron
    suppresses its members' own, so a paused lane leaves them with nothing.

    `one_shot` is the caller's, like `answer_pickup.routine_pickup`'s: the request spool lives
    in `scheduling`, which reads this package and cannot be read back.
    """
    if one_shot or info.cfg.triggers:
        return True
    if lane is not None and lane.get("cron"):
        return not lane.get("paused")
    return bool(info.cfg.cron)


def why_manual(lane: dict | None = None) -> str:
    """Why nothing starts this routine by itself — for a target that passes `reads` but not
    `fires_on_its_own`. Never asked of a routine that does fire.
    """
    if lane is not None and lane.get("cron") and lane.get("paused"):
        return f"its lane “{lane.get('name') or lane.get('id')}” is paused"
    if lane is not None:
        return (f"its lane “{lane.get('name') or lane.get('id')}” has no schedule, and it has "
                "no trigger of its own")
    return "it has no schedule, no lane and no trigger"


def why_off(info: registry.RoutineInfo) -> tuple[str, str]:
    """`(state, because)` for a routine that reads nothing. The two "off"s call for different
    moves, so they are never merged: `disabled` is the operator's switch and may be a pause,
    `retired` is the routine's own finish line reached and is permanent.
    """
    if info.retired:
        return "retired", "the routine reached its finish line and is done for good"
    return "disabled", "the operator switched this routine off (`enabled: false`)"


def reader_slugs(server: ServerConfig, home: Path) -> list[str]:
    """Every routine a message would be read by, sorted."""
    return sorted(s for s, i in registry.scan(server, home).items() if reads(i))


def suggest(server: ServerConfig, home: Path, target: str, *,
            exclude: tuple[str, ...] = ()) -> list[Suggestion]:
    """Where a message for `target` should go instead, best first (see the module docstring).

    `exclude` drops the sender: suggesting a routine its own report would be refused for
    addressing (itself) is no suggestion.
    """
    scan = registry.scan(server, home)
    live = {s: i for s, i in scan.items() if reads(i) and s != target and s not in exclude}
    out: dict[str, Suggestion] = {}

    def add(slug: str, why: str, job: str = "") -> None:
        if slug in live and slug not in out:
            out[slug] = Suggestion(slug, why, job)

    for slug, reader in sorted(live.items()):
        for t in jobs.load(reader.cfg.dir)["jobs"]:
            if t.get("origin") == target:
                add(slug, f"carries {target!r} as its job {t['id']!r}", t["id"])
    if (lane := lanes.lane_of(home, target)) is not None:
        for slug in lanes.member_slugs(lane):
            add(slug, f"fires beside it in the lane {lane.get('name') or lane.get('id')!r}")
    if (info := scan.get(target)) is None:
        return list(out.values())[:LIMIT]
    for store in sharedstores.stores_of(home, info.cfg.fs_write_roots):
        for slug in sharedstores.sharers(home, store):
            add(slug, f"shares the store {store.name}")
    if tags := set(info.cfg.tags):
        overlap = sorted(((sorted(tags & set(i.cfg.tags)), s) for s, i in live.items()
                          if tags & set(i.cfg.tags)), key=lambda pair: (-len(pair[0]), pair[1]))
        for common, slug in overlap:
            add(slug, f"shares the tag{'s' if len(common) > 1 else ''} {', '.join(common)}")
    return list(out.values())[:LIMIT]


def render(suggestions: list[dict], *, naming: str = "in the title") -> str:
    """The suggestions as one sentence the refusal carries — the same words on both channels.
    `naming` says where the sender names the carrying job: a report's title, a note's text.
    """
    if not suggestions:
        return "No routine that would read it is related to this one."
    parts = []
    for s in suggestions:
        line = f"{s['slug']!r} ({s['why']}"
        if s.get("job"):
            line += f" — address {s['slug']!r} and name the job {s['job']!r} {naming}"
        parts.append(line + ")")
    return "Routines that would read it: " + "; ".join(parts) + "."


def note_refusal(server: ServerConfig, target: Path) -> str | None:
    """Why a write creating the note `target` must not happen — None when it may.

    The store's own rule first (`sharedstores.note_refusal`: the addressee must share the
    store), then the reader's: a sharer that starts no run would never read it either. The
    suggestions are narrowed to the routines that share THIS store, because a note can reach
    no one else — anyone outside it is reached by an addressed `report`.
    """
    home = server.routines_home
    if err := sharedstores.note_refusal(home, target):
        return err
    if (hit := sharedstores.note_addressee(home, target)) is None:
        return None
    store, to = hit
    info = registry.info(server, home, to)
    if info is None or reads(info):
        return None
    state, because = why_off(info)
    sharing = set(sharedstores.sharers(home, store))
    here = [s.as_dict() for s in suggest(server, home, to) if s.slug in sharing]
    return (f"{to!r} shares the store {store.name} but is {state}: {because} — it starts no run, "
            f"so it would never read this note. Nothing was written. "
            f"{render(here, naming='in the note')} A note "
            "reaches only the routines sharing the store; to reach any other routine, send an "
            "addressed `report`.")
