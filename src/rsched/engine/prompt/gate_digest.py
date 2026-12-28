"""The digest's NEXT FIRE'S GATE block — the run is asked to write the checks for the fire after
it (`scheduling/gates/next_gate.py`, docs/run-gates.md). It shows what is in force for the next
fire, how the gate has done, the routine's own checks and the check vocabulary. Prompt text only;
`docs/prompt-anatomy.md` pins the wording and `tests/docs/test_prompt_anatomy.py` fails on drift.

Said ONCE, at boot, after the FINISH block. Absent wherever it could not take effect: a run that
asks no recipe revisions, a gate or `run_written` switch that is off, a gate with no `max_quiet`
floor.
"""

from __future__ import annotations

import json
from pathlib import Path

from rsched.config.routine import RoutineConfig
from rsched.engine.finish import recipeproposal
from rsched.engine.loop.run_context import RunContext
from rsched.measures import gate_yield
from rsched.scheduling.gates import checks as gate_checks
from rsched.scheduling.gates import next_gate

#: The file's own content is shown up to this many characters; a gate is a short list.
SHOWN_MAX = 1500


def _vocabulary() -> list[str]:
    """One line per check kind a run may write, its parameters and meaning from `checks.KINDS`."""
    out = []
    for kind, (meaning, spec) in gate_checks.KINDS.items():
        if kind == "script":
            continue
        params = ", ".join(f"{n}{'*' if req else ''}" for n, (_t, req, _h) in spec.items())
        out.append(f"  - {kind}({params}) — {meaning}")
    return out


def _standing(cfg: RoutineConfig) -> list[str]:
    """Which gate decides the next fire, and how the gate has done over its judged fires."""
    checks, source = next_gate.compose(cfg)
    if source["kind"] == "run":
        lines = [(f"  In force for the next fire: the gate a run wrote ({len(checks)} checks, "
                  f"backstop {checks[-1]['days']} days) — why: {source['why'] or '(none given)'}")]
    elif source.get("rejected"):
        lines = [("  In force for the next fire: the routine's own gate — the written one is "
                  f"set aside: {source['rejected']}")]
    else:
        lines = ["  In force for the next fire: the routine's own gate (no run has written one)"]
    r = gate_yield.reading(cfg.dir)
    if r["last_rejected"] and not source.get("rejected"):
        lines.append(f"  The last fire set a written gate aside: {r['last_rejected']}")
    if r["judged"]:
        lines.append(f"  Its last {r['judged']} judged fires: {r['skipped']} skipped, "
                     f"{r['before_checks']} admitted before any check was asked")
    if r["errored"]:
        # A gate that errored asked NO check — a deadline or a cancellation — so it is neither
        # a skip nor a finding, and reading it as an ordinary admitted fire hides it.
        lines.append(f"  And {r['errored']} fires whose gate decided nothing at all (a "
                     "deadline or a cancellation): no check was asked")
    if r["run_written"]["fires"]:
        lines.append(f"  Of those, {r['run_written']['fires']} asked a gate a run wrote, and "
                     f"{r['run_written']['skipped']} of them skipped")
        # A written check costs the fire just as much as the routine's own, and its ids are the
        # run's own: the row says on how many of those fires it was asked at all.
        lines += [(f"  A WRITTEN check that never let a fire skip: {c['id']} ({c['kind']}) "
                   f"answered work on all {c['asked']} asks it was written into — newest: "
                   f"{c['last']}")
                  for c in r["run_written"]["never_idle"]]
        lines += [(f"  A WRITTEN check that could not be READ at all: {c['id']} ({c['kind']}) "
                   f"was unreadable on all {c['asked']} asks it was written into, so every one "
                   f"of those fires was admitted by ignorance — newest: {c['last']}")
                  for c in r["run_written"]["always_unknown"]]
    lines += [(f"  A routine check that never let a fire skip: {c['id']} ({c['kind']}) "
               f"answered work on all {c['asked']} asks — newest: {c['last']}")
              for c in r["never_idle"]]
    lines += [(f"  A routine check that could not be READ at all: {c['id']} ({c['kind']}) "
               f"was unreadable on all {c['asked']} asks, so every one of those fires was "
               f"admitted by ignorance — newest: {c['last']}")
              for c in r["always_unknown"]]
    # The same predicate the setup surface uses, so the run and the operator cannot be told
    # two different things about one check's cost.
    lines += [(f"  A routine check close to the gate's deadline: {c['id']} ({c['kind']}) spent "
               f"{c['slowest']:.1f}s of the {cfg.run_gate.timeout_s}s deadline on its slowest "
               "ask — past the deadline no check is asked at all and the fire is admitted "
               "unjudged")
              for c in gate_yield.near_deadline(r["checks"], cfg.run_gate.timeout_s)]
    return lines


def block(ctx: RunContext) -> str:
    """The block as the digest's tail (a blank line, then `section`), or "" for a run that
    asks no recipe revisions — only a routine run with a future can answer it.
    """
    if not recipeproposal.asks_for_revisions(ctx):
        return ""
    sec = section(ctx.routine)
    return "\n\n" + sec if sec else ""


def section(cfg: RoutineConfig) -> str:
    """The block, or "" where a written gate could not take effect."""
    gate = cfg.run_gate
    floor = next_gate.floor_days(list(gate.checks))
    if not gate.enabled or not gate.run_written or floor is None:
        return ""
    path = Path(cfg.dir) / next_gate.FILE
    try:
        current = path.read_text(encoding="utf-8")[:SHOWN_MAX] if path.is_file() else ""
    except (OSError, UnicodeDecodeError):
        current = "(unreadable)"
    own = json.dumps(list(gate.checks), ensure_ascii=False)
    return "\n".join([
        (f"NEXT FIRE'S GATE ({next_gate.FILE} — what would make this routine's NEXT "
         "scheduled fire worth running; that fire is skipped, at no cost, when none of it "
         "holds):"),
        *_standing(cfg),
        ("Before you finish, write that file from what THIS run learned: "
        '{"why": "<what the next run would have to do>", "checks": [<check>, …]}. Its checks '
        "REPLACE the routine's own for the next fire. Watch the SOURCES your next work comes "
        "from — who will write, which file or feed will change, which date falls due — not a "
        "backlog this run could not drain: a check that finds work on every fire never lets one "
        "skip. Leave the file as it is when it is still right; delete it to hand the next fire "
        "back to the routine's own gate. Asked whatever you write: inbox freight, answers and "
        "store notes, a run that did not finish ok, a changed recipe, and the routine's "
        f"max_quiet backstop of {floor} days, which yours may shorten and never lengthen. A "
        "check that cannot establish its answer counts as work; a path or secret the routine "
        "is not granted sets the whole gate aside."),
        *([f"Its current content: {current}"] if current else []),
        f"The routine's own checks: {own}",
        "Check kinds (* = required; a check may also carry `id` and the `job` it watches):",
        *_vocabulary(),
    ])
