"""The deterministic checks a rule's `assists:` block names, and the registry that resolves them.

A library document declares a check by NAME and the implementation lives here: a rule is prose in a
git-synced multi-writer directory and must never be able to ship code. Every predicate is a pure
question about the SITUATION, never about the model's reasoning, and reads only what the run itself
can see. Precision is the whole budget: a line surfaced at the wrong moment is worse than none, so
prefer a predicate that misses to one that guesses. Outside its own moment each one is False.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rsched.core.paths import expand, within
from rsched.engine.goals import goals, personwords
from rsched.engine.loop.run_context import work_dir
from rsched.engine.observations.outcome import failure_tally_key
from rsched.git import libgit
from rsched.library.assists import PREDICATE_MOMENTS, Assist
from rsched.messages.reports import ledger
from rsched.messages.reports.threads import still_owed
from rsched.permissions.grantpolicy import REQUEST_ROUTE_MARK

from . import notebook


@dataclass(frozen=True)
class Situation:
    """Everything a predicate may look at. Fields absent at a moment are None."""

    loop: Any
    action: dict | None = None      # the action just emitted (observation, pre-finish)
    obs: dict | None = None         # the observation just returned (observation)
    child: dict | None = None       # a child's row as its parent is shown it (spawn, child-exit)
    ending: dict | None = None      # how the run closed out, as recorded (run-end)
    restart: dict | None = None     # the daemon exit cutting this run's turn (restart)

    @property
    def ctx(self):
        return self.loop.ctx


@dataclass(frozen=True)
class Predicate:
    moment: str
    check: Callable[[Situation], bool]
    describes: str      # what fired, shown to the model beside the rule's line


# -- observation: the call that just came back ----------------------------------------------


def repeated_failure(s: Situation) -> bool:
    """The SECOND failure of the same call: where a run either changes route or starts
    engineering around a wall. Asked through the seam that tallies `loop.failures`, so the two
    cannot disagree about whether a call failed.
    """
    if s.obs is None or s.action is None:
        return False
    key = failure_tally_key(s.ctx, s.action, s.obs)
    return bool(key) and s.loop.failures.get(key, 0) == 2


def capability_denied(s: Situation) -> bool:
    """A permission refused this run something, and it moved on without asking for it.

    The refusal happened at the validation seam (`ctx.last_denial_turn`) or comes back as the
    observation, carrying the one wording `GrantPolicy.request_route` renders.
    """
    action = s.action or {}
    if action.get("kind") == "ask_user" and action.get("request"):
        return False
    return (s.ctx.last_denial_turn == s.ctx.turn
            or REQUEST_ROUTE_MARK in str((s.obs or {}).get("error") or ""))


# -- boundary: what has happened since the last one -----------------------------------------


#: Unanswered deferred asks that make a run's ask policy worth surfacing; low on purpose.
_ASK_PILEUP = 3


def user_corrected(s: Situation) -> bool:
    """The user said something since the last boundary: what standing preference a correction
    implies is answerable now and stale later.
    """
    return s.ctx.user_replies > (s.loop.assists.user_replies or 0)


def asks_piling_up(s: Situation) -> bool:
    """Several decisions the run could not make, and did not wait for, are open at once."""
    return s.ctx.asks_deferred >= _ASK_PILEUP


#: Plain vocabulary in the two languages the operator writes. A false positive costs one line.
_RESULTS = (r"interviews?|repl(?:y|ies)|responses?|answers?|wins?|won|clients?|contracts?|"
            r"applications?|programm?es?|money|leads?|bookings?|results?|outcomes?|sales?|"
            r"antworten|ergebnisse?|zusagen|auftr[aä]ge?|kunden|bewerbungen?|geld|erfolge?")
_COMPLAINT = re.compile(
    rf"\b(?:do|did|are|have) you even\b"
    rf"|\b(?:no|zero|0|not a single|not one|none of the|kein(?:e|en)?|null)\s+"
    rf"(?:\w+\s+)?(?:{_RESULTS})\b"
    rf"|\b(?:get(?:ting)? better|need to improve|have to improve|not working|isn'?t working|"
    rf"doesn'?t work|does not work|useless|a waste of|nothing (?:came|comes|happened|to show)|"
    rf"what (?:have|are) you (?:even )?(?:done|doing)|where are the|why (?:is|are) there no)\b"
    rf"|\b(?:bringt nichts|funktioniert nicht|wo sind die|warum gibt es keine|"
    rf"nichts gebracht|besser werden)\b",
    re.IGNORECASE)


def questions_results(text: str) -> bool:
    """Do these words question what the routine PRODUCES (rather than how it works)?"""
    return bool(_COMPLAINT.search(text))


def outcome_questioned(s: Situation) -> bool:
    """The person's new words question the RESULTS. Easily misread as a correction of how the
    routine works, which buys more self-scrutiny instead of better results.

    Each message is read once, those delivered at boot included, and the transcript only when
    the person has spoken since the last look.
    """
    state, replies = s.loop.assists, s.ctx.user_replies
    if state.words_read is not None and state.words_read[0] == replies:
        return False
    texts = personwords.person_texts(goals.transcript_events(s.ctx.run_dir),
                                     brief=s.ctx.brief or "")
    start = state.words_read[1] if state.words_read is not None else 0
    state.words_read = (replies, len(texts))
    return any(questions_results(t) for t in texts[start:])


# -- pre-action: the one check whose moment is irreversible ---------------------------------


def uncheckpointed_repo_write(s: Situation) -> bool:
    """This action is about to edit a file inside a git repo the engine does not version, and
    whose working tree holds changes no commit can restore.

    A repo found CLEAN is an undo point for the rest of the run: remembered, never asked about
    again, and named on the write's observation, from which a resumed leg rebuilds the set.
    """
    action = s.action or {}
    if action.get("kind") not in ("write_file", "edit_file"):
        return False
    path = expand(str(action.get("path") or "").strip())
    routine_dir = s.ctx.routine.dir
    if not path.is_absolute() or path == routine_dir or within(routine_dir, path):
        return False        # the engine commits the routine's own tree itself at run end
    repo = next((p for p in [path, *path.parents] if (p / ".git").exists()), None)
    state = s.loop.assists
    if repo is None or repo in state.undo_points:
        return False
    if _dirty(repo):
        return True
    state.undo_points.add(repo)
    state.undo_found = repo
    return False


def _dirty(repo: Path) -> bool:
    """Does this working tree hold changes its HEAD cannot restore? A tree git cannot read is
    treated as dirty: this hold must not miss.
    """
    try:
        out = libgit.git(repo, "status", "--porcelain", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return True
    return out.returncode != 0 or bool(out.stdout.strip())


# -- pre-finish: the last moment the run can still act on what it knows ---------------------


#: Files a person judges by LOOKING at (or WATCHING) them rendered.
_RENDERED = (".html", ".htm", ".css", ".js", ".svg", ".pdf", ".tex",
             ".mp4", ".webm", ".mov", ".gif", ".apng", ".webp")
#: The utils through which a run sees a rendered page or image — or watches a moving one.
_LOOK_UTILS = frozenset({"browser-session", "vision", "video-extract"})


def unclosed_delivered_report(s: Situation) -> bool:
    """Another routine handed this run work and it is ending without an answer.

    `ctx.reports_open` is the engine's own bookkeeping; what is still owed is re-read from the
    reports at the moment of asking, since a thread can be closed in other ways.
    """
    owed = list(s.ctx.reports_open)
    if not owed:
        return False
    path = ledger.reports_path(s.ctx.server.routines_home)
    return bool(still_owed(ledger.read_reports(path), owed))


def rendered_output_unseen(s: Situation) -> bool:
    """This run wrote something people LOOK at and never looked at it. `turn_records` survives
    compaction, and its `brief` is the action's identifying field, whole.
    """
    looked = wrote = False
    for record in s.loop.turn_records:
        kind, brief = record.get("kind"), str(record.get("brief") or "")
        looked |= kind == "view_image" or (kind == "util" and brief in _LOOK_UTILS)
        wrote |= kind in ("write_file", "edit_file") and brief.lower().endswith(_RENDERED)
    return wrote and not looked


def notes_outgrew_memory(s: Situation) -> bool:
    """The routine's notes have outgrown its notebook, and this run has consolidated nothing: one
    that already wrote a memory note did what the line asks for. Both stores are read where the
    run's relative paths resolve — an open task's workspace, not the routine's dir.
    """
    if any(r.get("kind") == "memory_write" for r in s.loop.turn_records):
        return False
    return notebook.outgrown(work_dir(s.ctx))


# -- the run tree: both ends of a child's life ----------------------------------------------


#: Below this many characters a brief cannot carry what a child needs: it shares NONE of the
#: parent's context. A floor, not a target.
THIN_BRIEF = 400
#: What a brief must name to be actionable at all: somewhere to read or something to produce.
_PATH_MARKS = ("/", "artifacts", "http")


def spawned_a_thin_brief(s: Situation) -> bool:
    """A child was just started on a brief too short to stand alone, or naming nothing it can
    open. It cannot be re-briefed, only killed and restarted, so this is when it is fixable.
    """
    row = s.child
    if not isinstance(row, dict) or row.get("status") is not None:
        return False       # an EXIT row, not a start row
    brief = str(row.get("brief") or "")
    if not brief.strip():
        return False
    return len(brief) < THIN_BRIEF or not any(m in brief for m in _PATH_MARKS)


def child_fell_short(s: Situation) -> bool:
    """A child exited WITHOUT finishing `ok`: folding its summary onward would carry a claim the
    child itself declined to make.
    """
    if not isinstance(s.child, dict):
        return False
    return str(s.child.get("status") or "").strip().lower() not in ("", "ok")


# -- the leg's end: for whoever comes next --------------------------------------------------


#: Run states that are not mid-work: a run waiting for a person or a slot has no turn to cut.
_PARKED = ("waiting_user", "paused", "queued")


def children_killed_at_end(s: Situation) -> bool:
    """This run finished while children were still working, so they were terminated: their work
    is on disk and the next run's prompt does not mention it.
    """
    return isinstance(s.ending, dict) and int(s.ending.get("killed") or 0) > 0


def work_cut_by_daemon_exit(s: Situation) -> bool:
    """The daemon is exiting while this run is mid-work. The next leg would read a transcript
    that simply stops; the cause is knowable here and nowhere later.
    """
    return isinstance(s.restart, dict) and str(s.restart.get("state") or "") not in _PARKED


#: name -> (the check, what fired). The names and the moment each answers at are the library's
#: vocabulary (`PREDICATE_MOMENTS`), which the linter holds a rule's `predicate:` to.
_CHECKS: dict[str, tuple[Callable[[Situation], bool], str]] = {
    "repeated-failure": (repeated_failure,
        "the same call has now failed twice this run"),
    "capability-denied": (capability_denied,
        "a permission refused something this run wanted"),
    "user-corrected": (user_corrected,
        "the user just said something to this run"),
    "uncheckpointed-repo-write": (uncheckpointed_repo_write,
        ("this edits a git repo the engine does not version; its working tree "
         "holds changes no commit can restore")),
    "asks-piling-up": (asks_piling_up,
        "several decisions are waiting on the user"),
    "unclosed-delivered-report": (unclosed_delivered_report,
        "another routine handed you work this run and nobody has answered it"),
    "rendered-output-unseen": (rendered_output_unseen,
        "this run wrote pages or documents and never looked at them rendered"),
    "notes-outgrew-memory": (notes_outgrew_memory,
        ("your notes have piled up unconsolidated, or your memory index has grown "
         "past what a run reads")),
    "outcome-questioned": (outcome_questioned,
        "the person's words question what this routine PRODUCES"),
    "child-fell-short": (child_fell_short,
        "a child run you started just exited without finishing ok"),
    "thin-child-brief": (spawned_a_thin_brief,
        "you just started a child on a brief that may not stand on its own"),
    "children-killed-at-end": (children_killed_at_end,
        "children were still working when this run ended, so they were terminated"),
    "work-cut-by-daemon-exit": (work_cut_by_daemon_exit,
        "the daemon went down while this run was mid-work, cutting its turn"),
}

PREDICATES: dict[str, Predicate] = {
    name: Predicate(moment=PREDICATE_MOMENTS[name], check=check, describes=describes)
    for name, (check, describes) in _CHECKS.items()}


def satisfied(assist: Assist, situation: Situation) -> bool:
    """Does this assist's predicate hold now? One naming a predicate this engine does not know
    is inert, never fatal. May raise: `points.firing` reads that as "did not fire".
    """
    predicate = PREDICATES.get(assist.predicate)
    return predicate is not None and predicate.check(situation)
