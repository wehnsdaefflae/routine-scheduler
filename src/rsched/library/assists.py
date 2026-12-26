"""Rule ASSISTS: what a rule's `assists:` block may declare, how it is validated and read back.

An assist is a `(moment, predicate) -> line` declaration: a deterministic check over the
situation that surfaces the rule's operative line when the rule becomes relevant, and may have
the engine PERFORM one action with it (`performable.py`). Whether a run
COMPLIED is usually not in its trace, but whether a rule is relevant is, so a rule nobody can
check can still be timed. A document names a check and never ships one: the predicates are
code, in `engine/assists/predicates.py`, beside the runtime that delivers the line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from rsched.core.frontmatter import parse_lenient

from . import performable

#: What an assist does when it fires. `remind` puts the line in front of the model; `note` files
#: it to `state/notes.md`, whose tail the NEXT run's prompt carries; `hold` stops the action;
#: `action` has the engine run the entry's `perform:` and shows the model line and result.
PAYLOADS = ("remind", "note", "hold", "action")

#: moment -> the payloads it can carry. They are coupled because a chosen action can only be
#: reached by stopping it, a moment with no action in hand has nothing to stop, and at `run-end`
#: and `restart` there is no model left to remind. `pre-action` and `pre-finish` cost the run a
#: turn; `restart` alone is fired from outside the run, by a daemon that is exiting. An `action`
#: belongs to the two moments of the run's own work, where a turn still follows to read it.
MOMENT_PAYLOADS = {"pre-action": ("hold",), "observation": ("remind", "action"),
                   "boundary": ("remind", "action"), "pre-finish": ("remind",),
                   "child-exit": ("remind",), "spawn": ("remind",),
                   "run-end": ("note",), "restart": ("note",)}
MOMENTS = tuple(MOMENT_PAYLOADS)

#: The checks a rule may name -> the one moment each answers at. The engine implements exactly
#: these, so a retired name is a lint error rather than a silently dead assist.
PREDICATE_MOMENTS = {
    "repeated-failure": "observation",
    "capability-denied": "observation",
    "user-corrected": "boundary",
    "uncheckpointed-repo-write": "pre-action",
    "asks-piling-up": "boundary",
    "unclosed-delivered-report": "pre-finish",
    "rendered-output-unseen": "pre-finish",
    "notes-outgrew-memory": "pre-finish",
    "outcome-questioned": "boundary",
    "child-fell-short": "child-exit",
    "thin-child-brief": "spawn",
    "children-killed-at-end": "run-end",
    "work-cut-by-daemon-exit": "restart",
}

MAX_LINE_CHARS = 500
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_KEYS = {"id", "moment", "predicate", "payload", "line", "perform"}


@dataclass(frozen=True)
class Assist:
    """One valid declaration and the rule it belongs to."""

    rule: str
    id: str
    moment: str
    predicate: str
    payload: str
    line: str
    #: The action an `action` payload has the engine run, as authored; None for every other.
    perform: dict | None = field(default=None, hash=False)

    @property
    def key(self) -> str:
        """The assist's stable identity: the key of its once-per-run fire guard (named in the
        transcript, so a resumed leg rebuilds the guard) and of its tally.
        """
        return f"{self.rule}/{self.id}"


def normalize_assists(raw: object, *, rule: str = "") -> tuple[list[Assist], list[str]]:
    """Validate one rule's `assists:` block. Returns (assists, problems).

    An invalid entry is dropped and reported, never raised: a bad edit costs one assist, not
    every run that holds the rule. The linter turns the same problems into authoring errors.
    """
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], ["assists must be a LIST of assist entries"]
    out: list[Assist] = []
    problems: list[str] = []
    seen: set[str] = set()
    for n, item in enumerate(raw, 1):
        assist, problem = _entry(item, rule=rule, seen=seen)
        if assist is None:
            problems.append(f"assists[{n}]: {problem}")
        else:
            out.append(assist)
    return out, problems


def _entry(item: object, *, rule: str, seen: set[str]) -> tuple[Assist | None, str]:
    """One entry as an Assist, or None and what is wrong with it. `seen` collects the ids of
    this rule, an otherwise invalid entry's included.
    """
    if not isinstance(item, dict):
        return None, "each entry must be a mapping"
    if unknown := set(item) - _KEYS:
        return None, (f"unknown key(s) {sorted(unknown)} — an assist is "
                      "id / moment / predicate / payload / line, and `perform` with "
                      "payload `action`")
    assist = Assist(rule=rule, id=str(item.get("id") or ""),
                    moment=str(item.get("moment") or ""),
                    predicate=str(item.get("predicate") or ""),
                    payload=str(item.get("payload") or "remind"),
                    line=" ".join(str(item.get("line") or "").split()),
                    perform=item.get("perform"))
    if problem := _id_problem(assist.id, seen):
        return None, problem
    seen.add(assist.id)
    problem = (_moment_problem(assist) or _line_problem(assist.line)
               or _perform_problem(assist))
    return (None, problem) if problem else (assist, "")


def _id_problem(aid: str, seen: set[str]) -> str:
    if not _ID.match(aid):
        return f"'id' must be a short kebab-case name, got {aid!r}"
    return f"duplicate id {aid!r} in this rule" if aid in seen else ""


def _moment_problem(assist: Assist) -> str:
    """Why this moment, predicate and payload do not go together; "" when they do."""
    moment, predicate, payload = assist.moment, assist.predicate, assist.payload
    if moment not in MOMENTS:
        return f"'moment' must be one of {list(MOMENTS)}, got {moment!r}"
    if predicate not in PREDICATE_MOMENTS:
        return (f"unknown predicate {predicate!r} — the engine resolves these by name and "
                f"knows {sorted(PREDICATE_MOMENTS)}; a library document declares a check, "
                "it never ships one")
    if PREDICATE_MOMENTS[predicate] != moment:
        return (f"predicate {predicate!r} answers at the "
                f"{PREDICATE_MOMENTS[predicate]!r} moment, not {moment!r}")
    if payload not in PAYLOADS:
        return (f"'payload' must be one of {list(PAYLOADS)} — the `scaffold` rung "
                "(pre-filling a draft) is not built, so it is deliberately not in the "
                "vocabulary")
    if payload not in MOMENT_PAYLOADS[moment]:
        return (f"the {moment!r} moment carries {list(MOMENT_PAYLOADS[moment])}, not "
                f"{payload!r} — a chosen action can only be reached by STOPPING it, and a "
                "moment with no action in hand has nothing to stop")
    return ""


def _perform_problem(assist: Assist) -> str:
    """Why the entry's `perform:` and its payload do not fit; "" when they do."""
    if assist.payload == "action":
        return performable.problem(assist.perform)
    return ("" if assist.perform is None else
            f"'perform' needs payload `action`, not {assist.payload!r}")


def _line_problem(line: str) -> str:
    if not line:
        return ("'line' must carry the rule's operative instruction — the text surfaced at "
                "the moment. Author it deliberately; it is never auto-truncated from the "
                "rule body")
    if len(line) > MAX_LINE_CHARS:
        return (f"'line' is {len(line)} characters — at most {MAX_LINE_CHARS}. It is read "
                "at a moment the run is busy; the full rationale stays in the rule, "
                "reachable with read_rule")
    return ""


def read_library_assists(rules_home: Path) -> list[Assist]:
    """Every valid assist every library rule declares, in slug order. An unreadable or malformed
    rule contributes nothing, so it cannot break a boot.
    """
    home = Path(rules_home)
    if not home.is_dir():
        return []
    out: list[Assist] = []
    for path in sorted(home.glob("*.md")):
        try:
            meta, _ = parse_lenient(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        out.extend(normalize_assists(meta.get("assists"), rule=path.stem)[0])
    return out


def for_rules(rules_home: Path, held: list[str]) -> list[Assist]:
    """The assists of the rules a routine HOLDS. Holding the rule is the person's decision that
    the routine practises it; an assist changes only when the line is read, never what the
    routine may do.
    """
    slugs = set(held or [])
    return [a for a in read_library_assists(rules_home) if a.rule in slugs]


def performed_by(raw: object, *, rule: str) -> list[Assist]:
    """The valid entries of a rule's `assists:` block that have the engine PERFORM something."""
    return [a for a in normalize_assists(raw, rule=rule)[0] if a.payload == "action"]
