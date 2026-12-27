"""The setup surface's rows about the ROUTINE ITSELF — read from its own files and runs, where
the other emitters read what the library declares: when it fires (`schedule_nodes`), the phase
it records (`phase_nodes`), the outcome it exists to produce (`outcome_nodes`), where its runs'
actions go (`overhead_nodes`), what its gate has done (`gate_nodes`) and what its scripts take of
the scheduler's own code (`script_nodes`).

Every one is the routine's own to close — its `source` names a lane, a gate check or the recipe,
never a library document, so the library watch files none of them as drift. A conversation has
no schedule, recipe or gate of its own and is skipped by the one predicate, `is_conversation`.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.config import RoutineConfig, ServerConfig
from rsched.core.paths import directly_under, read_json
from rsched.execution import scriptapi, scripts
from rsched.fleet import lanes
from rsched.library import donewhen
from rsched.measures import gate_yield, overhead_reading
from rsched.runs import finishline

from .nodes import BLOCKS, NOTE, node

_OUTCOME_SOURCE = {"recipe": "outcome"}
_OUTCOME_EFFECT = ("nothing a run does can fail its principal: every judge reads the routine's "
                   "own account, so one that achieves nothing still reads as healthy")


def is_conversation(server: ServerConfig, routine_dir: Path) -> bool:
    """Is this dir a conversation? — `paths.directly_under`, the one definition of run kind, so
    no two rows can disagree. A server with no conversations home has no conversations, and a
    dir that cannot be resolved is under nothing.
    """
    return directly_under(routine_dir, getattr(server, "conversations_home", None))


def names_a_measure(text: str, measure_ids: list[str]) -> bool:
    """Does a Done-when line's text name one of the measures by its id, as a word?"""
    return any(re.search(rf"(?<![\w-]){re.escape(mid)}(?![\w-])", text, re.IGNORECASE)
               for mid in measure_ids)


def schedule_nodes(server: ServerConfig, cfg: RoutineConfig) -> list[dict]:
    """Does this routine's file say WHEN it actually runs? Three NOTE rows, at most one:

    - `schedule:goal` — it reached its finish line, so nothing fires it any more. A success, so
      no fix: reopening is a decision about the work, taken where the finish line is edited;
    - `schedule:cron` — a lane with a schedule suppresses its members' own crons, so a member
      that kept one names a time it will never fire at;
    - `schedule:none` — no cron of its own and no scheduled lane: nothing on a clock starts it,
      which is a good on-demand design and indistinguishable from an oversight.

    Only the LANE is asked: a shared store and tags fire nothing (docs/lanes-tags.md). A
    disabled routine already says it does not run.
    """
    if not cfg.enabled:
        return []
    if why := finishline.reached(finishline.load(cfg.dir)):
        return [node("schedule:goal", "retired", NOTE,
                     f"{why}, so this routine is FINISHED and nothing fires it any more",
                     "its schedule is inert and a lane chain skips it; the Decisions page "
                     "carries the card that retires it for good")]
    try:
        scheduling = next((lane for lane in lanes.list_lanes(server.routines_home)
                           if cfg.slug in lanes.member_slugs(lane) and lane.get("cron")), None)
    except OSError:
        return []
    if scheduling and cfg.cron:
        paused = " (currently PAUSED, so nothing fires at all)" if scheduling.get("paused") else ""
        # the prose can only NAME the lane; `source` and the fix carry its id, the addressable half
        return [node("schedule:cron", "suppressed", NOTE,
                     f"its lane {scheduling['name']!r} carries a schedule, which suppresses "
                     "every member's own cron",
                     f"this file records {cfg.cron!r} while the routine actually fires with "
                     f"the lane at {scheduling['cron']!r}{paused}",
                     {"kind": "lane_schedule", "lane": scheduling["id"],
                      "name": scheduling["name"]}, {"lane": scheduling["id"]})]
    if not scheduling and not cfg.cron:
        how = ("a trigger, a hand fire, or another run's schedule_run" if cfg.triggers
               else "a hand fire from the console, or another run's schedule_run")
        return [node("schedule:none", "unscheduled", NOTE,
                     "it has no cron of its own and no lane schedules it",
                     f"nothing on a clock starts this routine; it runs only on {how}",
                     {"kind": "set_schedule"})]
    return []


def phase_nodes(server: ServerConfig, cfg: RoutineConfig) -> list[dict]:
    """Does `state/phase.json` record the phase under the key the engine reads?

    The engine reads `phase`, one of the two ways a run counts as having ENTERED a stage. A file
    keyed otherwise looks right and matches nothing: the digest still shows the object, but a
    stage entered only by recording it is never counted.

    Asked only of a routine whose recipe TRACKS a phase — it names `phase.json` or carries a
    `## Phases` heading. An ABSENT file is a gap only once a run has completed without recording
    one: before that it is the first run's. A conversation declares a phase and by design never
    writes the file, so it is skipped.
    """
    routine_dir = Path(cfg.dir)
    if is_conversation(server, routine_dir):
        return []
    main = routine_dir / "main.md"
    if not main.is_file():
        return []
    recipe = main.read_text(encoding="utf-8", errors="replace")
    for stage in sorted((routine_dir / "stages").glob("*.md")):
        recipe += stage.read_text(encoding="utf-8", errors="replace")
    if "phase.json" not in recipe and "## Phases" not in recipe:
        return []
    raw = read_json(routine_dir / "state" / "phase.json")
    if raw is None:
        if not any((routine_dir / "runs").glob("*/result.md")):
            return []
        return [node("state:phase", "absent", NOTE,
                     "its recipe declares phases but no completed run has recorded one",
                     "the digest reports no phase and a stage entered only by recording it "
                     "is never counted; the next run that records a phase fixes it",
                     {"kind": "fix_phase", "expected": "phase"})]
    if not isinstance(raw, dict) or not str(raw.get("phase") or "").strip():
        found = ", ".join(sorted(raw)) if isinstance(raw, dict) and raw else "nothing"
        return [node("state:phase", "mis-keyed", NOTE,
                     "state/phase.json does not record the phase under the `phase` key",
                     f"the engine reads `phase`; this file holds {found}. The digest still "
                     "shows the object, but a stage entered only by recording it is never "
                     "counted",
                     {"kind": "fix_phase", "expected": "phase"})]
    return []


def outcome_nodes(server: ServerConfig, cfg: RoutineConfig) -> list[dict]:
    """Does this routine say, and measure, what it exists to produce? A recipe whose Done-when
    names only process can be met in full by a run that produces nothing, so three questions are
    asked in order and the first unanswered one is a BLOCKS row (`declare_outcome`, its
    `missing` naming the absent half):

    1. does routine.yaml declare an OUTCOME contract — who the results are for, and the numbers
       that say they came?
    2. does `scripts/outcome.py` exist to compute them?
    3. does a `## Done when` line NAME one of the measures by its id, so every run answers for
       the outcome in its accounting?

    Skipped for a conversation (its goals are its person's words), a routine that starts no run
    (switched off or finished) and one with no `main.md`, which the loader already reports.
    """
    routine_dir = Path(cfg.dir)
    if is_conversation(server, routine_dir) or not cfg.enabled:
        return []
    if not (routine_dir / "main.md").is_file():
        return []
    if finishline.goal_reached(routine_dir):
        return []
    # a stand-in config that declares no outcome field reads as one that declares no outcome
    contract = getattr(cfg, "outcome", None)
    if contract is None:
        return [node("recipe:outcome", "undeclared", BLOCKS,
                     "it declares no outcome — nothing says, as a number, what it exists to "
                     "produce for its principal", _OUTCOME_EFFECT,
                     {"kind": "declare_outcome", "missing": "an outcome contract in "
                      "routine.yaml"}, _OUTCOME_SOURCE)]
    if not (routine_dir / "scripts" / "outcome.py").is_file():
        return [node("recipe:outcome", "unmeasured", BLOCKS,
                     "it declares an outcome but has no scripts/outcome.py to measure it",
                     "every run records an outcome error instead of a reading",
                     {"kind": "declare_outcome", "missing": "scripts/outcome.py"},
                     _OUTCOME_SOURCE)]
    ids = [m.id for m in contract.measures]
    if not any(names_a_measure(line["text"], ids) for line in donewhen.read(routine_dir)):
        return [node("recipe:outcome", "process-only", BLOCKS,
                     "no `## Done when` line names one of its measures "
                     f"({', '.join(ids)})", _OUTCOME_EFFECT,
                     {"kind": "declare_outcome",
                      "missing": "a Done-when line naming one of its measures"},
                     _OUTCOME_SOURCE)]
    return []


def overhead_nodes(server: ServerConfig, cfg: RoutineConfig) -> list[dict]:
    """Do this routine's runs go to its task? Over the fleet bar (`measures/overhead_reading`)
    the row says so with the figure and names the remedy: revise the RECIPE, which is where the
    bookkeeping is built in — no setting removes it.

    A NOTE: nothing a run calls fails because of it, and `rsched validate` does not go red on a
    measurement. Skipped for a conversation and for a routine that starts no run, whose last
    runs describe a recipe nothing is running.
    """
    routine_dir = Path(cfg.dir)
    if is_conversation(server, routine_dir) or not cfg.enabled:
        return []
    r = overhead_reading.reading(Path(server.routines_home), cfg.slug, routine_dir)
    if r is None or not r["over"]:
        return []
    share = f"{round(100 * r['median'])}%"
    return [node("recipe:overhead", "process-dominated", NOTE,
                 f"its runs are dominated by its own process: {overhead_reading.describe(r)}",
                 "most of every run is spent keeping the routine's own records instead of "
                 "doing its task",
                 {"kind": "revise_recipe", "share": share}, {"recipe": "overhead"})]


def gate_nodes(server: ServerConfig, cfg: RoutineConfig) -> list[dict]:
    """The routine's own gate checks that cost it something (`measures/gate_yield`): one that
    answered "work" on every ask, and one that could not be READ on any — the same symptom with
    the opposite cause — and one whose slowest ask came within `near_deadline` of the gate's
    own `timeout_s`, which nothing else in the record would ever show. Each row carries its
    figure and the check's newest reason, usually the diagnosis, and the remedy `edit_gate`.

    A NOTE: the gate costs seconds per fire and fails nothing, and the work it admits may be
    real. Skipped for a conversation, a routine that starts no run, and one with no gate on.
    """
    # a stand-in config that declares no gate field reads as one whose gate is off
    gate = getattr(cfg, "run_gate", None)
    if gate is None or not gate.enabled or not cfg.enabled:
        return []
    routine_dir = Path(cfg.dir)
    if is_conversation(server, routine_dir):
        return []
    reading = gate_yield.reading(routine_dir)
    return [node(f"gate:{c['id']}", "never-idle", NOTE,
                 f"its gate check {c['id']} ({c['kind']}) answered work on all {c['asked']} "
                 f"of its last asks — newest: {c['last']}",
                 "a check that always finds work never lets a fire skip, so the gate saves "
                 "nothing while it stands",
                 {"kind": "edit_gate", "check": c["id"]}, {"gate": c["id"]})
            for c in reading["never_idle"]] + [
            node(f"gate-unknown:{c['id']}", "always-unknown", NOTE,
                 f"its gate check {c['id']} ({c['kind']}) could not be READ on any of its "
                 f"last {c['asked']} asks — newest: {c['last']}",
                 "an unreadable check admits every fire by ignorance, which reads exactly "
                 "like finding work; fix the query or drop the check",
                 {"kind": "edit_gate", "check": c["id"]}, {"gate": c["id"]})
            for c in reading["always_unknown"]] + [
            node(f"gate-slow:{c['id']}", "near-deadline", NOTE,
                 f"its gate check {c['id']} ({c['kind']}) spent {c['slowest']:.1f}s of the "
                 f"gate's {gate.timeout_s}s deadline on its slowest ask",
                 "a check this close to the deadline loses the whole fire the day it slows "
                 "down: past it no check is asked at all and the fire is ADMITTED unjudged, "
                 "costing a run",
                 {"kind": "edit_gate", "check": c["id"]}, {"gate": c["id"]})
            for c in gate_yield.near_deadline(reading["checks"], gate.timeout_s)]


def script_nodes(cfg: RoutineConfig) -> list[dict]:
    """The routine's scripts that reach the scheduler's own code past `rsched.api`, one row each
    — and those that declare they work on its source, which is a deliberate exception and so
    carries no fix, but is always shown.

    A NOTE: such a script runs today and breaks at the release that moves what it imports.
    """
    routine_dir = Path(cfg.dir)
    rows = [node(f"script:{name}", "undeclared", NOTE,
                 f"scripts/{name}.py: {'; '.join(found)}",
                 "nothing keeps such an import working from one release to the next",
                 {"kind": "use_api", "name": name, "expected": scriptapi.DECLARATION},
                 {"script": name})
            for name, found in scriptapi.script_findings(routine_dir).items()]
    reported = {row["id"] for row in rows}
    return rows + [
        node(f"script:{s['name']}", "exempt", NOTE,
             f"scripts/{s['name']}.py declares `uses: {scriptapi.SOURCE}`",
             "it imports a scheduler checkout on purpose, so its imports are not checked",
             source={"script": s["name"]})
        for s in scripts.list_scripts(routine_dir)
        if scriptapi.SOURCE in s["uses"] and f"script:{s['name']}" not in reported]
