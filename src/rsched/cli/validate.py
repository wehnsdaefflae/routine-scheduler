"""`rsched validate`: is this instance's config well-formed, coherent and flyable?

Each check returns `Finding`s and none of them prints. Only a fatal finding fails the command:
a judgement — a one-provider failover chain, a recipe's phrasing, the judge's model — is a note,
because a check that failed the command over a judgement would be switched off.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from rsched.config import RoutineConfig, ServerConfig, load_routine
from rsched.config.rolechecks import chain_problems, roles_problem, system_model_problems
from rsched.fleet import lanes
from rsched.lint.recipe import recipe_errors, recipe_notes, tool_name_breaches
from rsched.runs import isolation
from rsched.scheduling.gates import admit_script, checks
from rsched.setup.nodes import BLOCKS
from rsched.setup.remedies import surface_lines
from rsched.setup.surface import routine_surface

from . import instance, judge_model


@dataclass(frozen=True)
class Finding:
    """One line about a routine, and whether it fails the command."""

    line: str
    fatal: bool = False


def _gate_findings(server: ServerConfig, cfg: RoutineConfig) -> list[Finding]:
    """A run gate that cannot be prepared refuses the fire before its first turn, and the fire
    that finds out may be days away.

    A folder check pointed at a FILE is the opposite failure and just as quiet: it is
    answerable by nothing, every ask counts as work, and the fire goes ahead. Fatal, because
    the config can only be wrong — and said here, where its author is looking, rather than
    never.
    """
    gate = getattr(cfg, "run_gate", None)
    found = [Finding(f"FAIL  gate · {line}", fatal=True)
             for line in checks.folder_problems(gate.checks if gate else [], cfg.dir)]
    if not admit_script.asks_a_script(cfg):
        return found
    return [*found,
            *(Finding(f"FAIL  gate · its run gate cannot be prepared: {line}", fatal=True)
              for line in admit_script.header_problems(cfg.dir, server.libraries_home))]


def _setup_findings(server: ServerConfig, cfg: RoutineConfig) -> list[Finding]:
    """Setup coherence: a config can parse perfectly and still hold a rule telling the routine to
    write where it may not. Only a blocking row is fatal.
    """
    try:
        nodes = routine_surface(server, cfg)["nodes"]
        return [Finding(line, fatal=node["severity"] == BLOCKS)
                for node in nodes for line in surface_lines({"nodes": [node]})]
    except (OSError, ValueError) as exc:      # a broken library must not fail validate
        return [Finding(f"NOTE  setup surface unavailable: {exc}")]


def _model_notes(server: ServerConfig, cfg: RoutineConfig) -> list[Finding]:
    """Whether each role's chain can fail over, and what the claim judge runs on."""
    judge = (judge_model.shared_model_note(server, cfg.models),
             judge_model.unscored_note(server, cfg.models))
    return [*(Finding(f"NOTE  failover · {line}") for line in chain_problems(server, cfg.models)),
            *(Finding(f"NOTE  verifier · {line}") for line in judge if line)]


def _recipe_findings(cfg: RoutineConfig) -> list[Finding]:
    """The recipe's contract defects and any tool-name finding above its baseline are fatal; its
    phrasing is a note.
    """
    contract = recipe_errors(cfg.dir) + tool_name_breaches(cfg.dir.name, cfg.dir)
    return [*(Finding(f"FAIL  recipe · {line}", fatal=True) for line in contract),
            *(Finding(f"NOTE  recipe · {line}")
              for line in recipe_notes(cfg.dir, cfg.capabilities))]


def routine_findings(server: ServerConfig, routine_dir: Path) -> list[Finding]:
    """Everything one routine's files get wrong or are worth a note, in the order it is printed.

    The checks that read the model catalog are skipped when it is empty: a membership test
    against nothing accuses everyone, and a chain check over nothing praises everyone.
    """
    cfg, problems = load_routine(routine_dir)
    if cfg and server.models and (stale := roles_problem(server, cfg.models)):
        problems.append(stale)
    if cfg and (refused := isolation.refusal(server, cfg)):
        problems.append(refused)
    found = [Finding(f"- {problem}", fatal=True) for problem in problems]
    if cfg is None:
        return found
    return [*found, *_gate_findings(server, cfg), *_setup_findings(server, cfg),
            *(_model_notes(server, cfg) if server.models else []), *_recipe_findings(cfg)]


def instance_notes(server: ServerConfig) -> list[str]:
    """What is incoherent about the instance rather than any one routine: the server's own model
    pointers, and lanes. Notes only — an empty lane is normal while one is being built, and a
    member that is no longer a routine is stale bookkeeping the chain skips.
    """
    model = system_model_problems(server)
    try:
        all_lanes = lanes.list_lanes(server.routines_home)
    except OSError:
        return model
    live = ({p.name for p in server.routines_home.iterdir() if (p / "routine.yaml").is_file()}
            if server.routines_home.is_dir() else set())
    empty = [f"lane {ln['name']!r} ({ln['id']}) has a schedule ({ln['cron']!r}) but no members "
             "— it fires nothing on every tick"
             for ln in all_lanes if ln.get("cron") and not lanes.member_slugs(ln)]
    phantom = [f"lane {ln['name']!r} ({ln['id']}) names {slug!r}, which is not a routine — "
               "the chain skips it every fire; remove it from the lane"
               for ln in all_lanes for slug in lanes.member_slugs(ln) if slug not in live]
    return model + empty + phantom


def _targets(server: ServerConfig, named: str | None) -> list[Path]:
    """The one routine named, else every routine directory of the instance."""
    if named:
        return [instance.routine_dir(server, named)]
    if not server.routines_home.is_dir():
        return []
    return sorted(p for p in server.routines_home.iterdir()
                  if p.is_dir() and not p.name.startswith("."))


def cmd_validate(args: argparse.Namespace) -> int:
    """Print every finding; 1 when the server config has a problem or any finding is fatal."""
    server, problems = instance.read_config()
    # On stdout, unlike the other commands: here the problems are the document.
    for line in problems:
        print(f"server config: {line}")
    if not server.models:
        print("server config: the model catalog is empty or could not be read — model names "
              "not checked (composing it needs secrets.env, which a sandboxed run cannot read; "
              "run this from an unjailed shell for the real check)")
    failed = bool(problems)
    for routine_dir in _targets(server, args.routine):
        found = routine_findings(server, routine_dir)
        fatal = any(f.fatal for f in found)
        failed = failed or fatal
        print(f"{routine_dir.name}: {'PROBLEMS' if fatal else 'ok'}")
        for finding in found:
            print(f"  {finding.line}")
    for line in instance_notes(server):
        print(f"instance: {line}")
    return 1 if failed else 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `validate`."""
    parser = sub.add_parser("validate", help="validate server config and routine.yaml files")
    parser.add_argument("routine", nargs="?", help="one routine (default: all)")
    parser.set_defaults(fn=cmd_validate)
