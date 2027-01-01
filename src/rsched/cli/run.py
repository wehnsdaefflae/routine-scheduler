"""`rsched run-once` and `rsched engine-run`: execute one run in this process.

`run-once` is a person at a terminal, watching the event stream. `engine-run` is what the daemon
spawns for every run: quiet, with the run's timestamp fixed by its spawner.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys

from rsched.config import EFFORT_LEVELS, MODEL_KINDS, ROUTINE_MODEL_ROLES, load_server_config
from rsched.core import leftovers, oomrank, runguard
from rsched.core.paths import expand
from rsched.endpoints.instrument import FileSink, set_sink
from rsched.engine.loop import control, runtime
from rsched.runs.registry import homes_fingerprint
from rsched.setup.routine import is_conversation

from . import instance
from .render import render_event

#: A finished run's status → the process exit code. A partial run did its job as far as it
#: went — 0; an abort is the shell's SIGINT 130.
RUN_EXIT_CODES = {"ok": 0, "partial": 0, "failed": 1, "aborted": 130}


def parse_model_overrides(values: list[str] | None) -> dict[str, str]:
    """`--model main=gpt-4o` pairs as {role: catalog model name}; a repeated role's last wins."""
    out: dict[str, str] = {}
    for val in values or []:
        kind, _, name = val.partition("=")
        if not (kind and name):
            raise SystemExit(f"--model expects kind=name (a catalog model), got {val!r}")
        if kind not in ROUTINE_MODEL_ROLES:
            raise SystemExit(f"--model kind must be one of {ROUTINE_MODEL_ROLES}, got {kind!r}")
        out[kind] = name
    return out


def parse_effort_overrides(values: list[str] | None) -> dict[str, str]:
    """`--effort main=high` pairs as {role: reasoning level}. Chat roles only: a decision model
    has no reasoning effort to set.
    """
    out: dict[str, str] = {}
    for val in values or []:
        kind, _, level = val.partition("=")
        if kind not in MODEL_KINDS or level not in EFFORT_LEVELS:
            raise SystemExit(f"--effort expects kind=level, kind one of {MODEL_KINDS} and "
                             f"level one of {EFFORT_LEVELS}, got {val!r}")
        out[kind] = level
    return out


def _print_event(event: dict) -> None:
    print(render_event(event), flush=True)


def cmd_run_once(args: argparse.Namespace) -> int:
    """Run a routine now; the exit code is the run's own outcome, 2 when it could not start."""
    server = instance.load_server("config")
    routine_dir = instance.routine_dir(server, args.routine)
    if not (routine_dir / "routine.yaml").exists():
        print(f"no routine at {routine_dir} (missing routine.yaml)", file=sys.stderr)
        return 2

    # Ctrl-C is the abort, never a KeyboardInterrupt: the flag ends a command in flight — which
    # runs in a session of its own, so the terminal's SIGINT never reaches it — and the run then
    # writes its own `aborted` close-out. A signal carries no sender, so each handler records
    # who it stands for.
    signal.signal(signal.SIGTERM,
                  lambda *_: control.signalled("signal", "SIGTERM to `rsched run-once`"))
    signal.signal(signal.SIGINT,
                  lambda *_: control.signalled("user", "interrupted at the terminal (Ctrl-C)"))
    try:
        status, run_dir = runtime.run_routine(
            routine_dir, server, model_overrides=parse_model_overrides(args.model),
            effort_overrides=parse_effort_overrides(args.effort),
            on_event=None if args.quiet else _print_event)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"run dir: {run_dir}", file=sys.stderr)
    return RUN_EXIT_CODES.get(status, 1)


def cmd_engine_run(args: argparse.Namespace) -> int:
    """Run a routine for the daemon that spawned this process.

    The process inherits nothing, so the config and the homes it must resolve to are both named
    by the spawner: a default would silently adopt the production instance, and a disagreement
    between the two is refused, never reconciled.
    """
    # First, in the daemon's line shape: the daemon re-emits a finished run's stderr by the level
    # name in each line. WARNING, because it re-emits nothing below that and holds the pipe in
    # its memory.
    logging.basicConfig(level=logging.WARNING, format=instance.LOG_FORMAT)
    # Before anything is spawned that would inherit the old rank: under memory pressure the
    # kernel then takes a run, never the daemon.
    if problem := oomrank.mark_run_expendable():
        logging.getLogger("rsched.engine").warning(problem)

    config_path = expand(args.config)
    if not config_path.is_file():
        print(f"error: --config {config_path}: no such file — the spawning process named a "
              "config this process cannot read", file=sys.stderr)
        return 2
    server, _ = load_server_config(config_path)
    homes = homes_fingerprint(server)
    if homes != args.homes:
        print(f"error: --homes mismatch — {config_path} does not resolve to the run homes "
              f"the spawning process is using; refusing to run.\n"
              f"  spawner: {args.homes}\n  config:  {homes}", file=sys.stderr)
        return 2
    routine_dir = instance.routine_dir(server, args.routine)
    # A routine's run ends with everything it started. The guard ends what is left below the
    # engine; the mark is what the daemon searches by after an engine that died with its guard.
    # A conversation keeps a session from one reply to the next, so it gets neither.
    if not is_conversation(server, routine_dir):
        if (code := runguard.stand_guard()) is not None:
            return code   # this process was the guard; the run happened in its child
        os.environ[leftovers.RUN_MARK] = leftovers.run_mark(args.routine, args.run_ts)
    # This process cannot reach the daemon's event bus, so every model call is recorded in a
    # sidecar file the daemon tails and republishes.
    if args.run_ts:
        set_sink(FileSink(routine_dir / "runs" / args.run_ts / "llm-tasks.jsonl"))
    # The handler records only that a signal arrived. A door that knows who asked (a console
    # cancel, `rsched abort`) leaves its mark in the run directory first, and that one wins.
    signal.signal(signal.SIGTERM,
                  lambda *_: control.signalled("signal", "SIGTERM to the engine process"))
    try:
        status, _ = runtime.run_routine(routine_dir, server, run_ts=args.run_ts,
                                        resume_from=args.run_ts if args.resume else None)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return RUN_EXIT_CODES.get(status, 1)


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `run-once` and the internal `engine-run`."""
    once = sub.add_parser("run-once", help="execute one routine run now, streaming events")
    once.add_argument("routine", help="routine slug (under routines_home) or a directory path")
    once.add_argument("--model", action="append",
                      help="override a routine model role: kind=name (a catalog model — a "
                           "decision model for decision/decision_media; kind: "
                           f"{'|'.join(ROUTINE_MODEL_ROLES)}, repeatable)")
    once.add_argument("--effort", action="append",
                      help=f"override a role's reasoning effort: kind=level (kind: "
                           f"{'|'.join(MODEL_KINDS)}; level: {'|'.join(EFFORT_LEVELS)}; "
                           "repeatable)")
    once.add_argument("--quiet", action="store_true", help="no event stream on stdout")
    once.set_defaults(fn=cmd_run_once)

    engine = sub.add_parser("engine-run", help="internal: run a routine (spawned by the daemon)")
    engine.add_argument("routine")
    engine.add_argument("--run-ts", required=True)
    engine.add_argument("--config", required=True,
                        help="the server config the SPAWNING process loaded — no default, so "
                             "this process can never adopt a config nobody pointed it at")
    engine.add_argument("--homes", required=True,
                        help="the spawner's run homes (registry.homes_fingerprint); a config "
                             "that resolves to different homes is refused")
    engine.add_argument("--resume", action="store_true",
                        help="rehydrate the run's transcript and continue it")
    engine.set_defaults(fn=cmd_engine_run)
