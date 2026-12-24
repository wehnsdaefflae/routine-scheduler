"""`rsched abort` and `rsched drain`: the commands that act on runs in flight.

`drain` quiesces the instance before a deploy restarts it. It runs before the restart because a
shutdown is bounded to seconds and a run lasts minutes to hours. It pauses scheduling and waits;
it never kills a run and never restarts anything, and its exit code lets `&&` stop the deploy.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

from rsched.config import ServerConfig
from rsched.core.ids import parse_run_id
from rsched.daemon import restart
from rsched.daemon.runner_state import abort_process
from rsched.runs import abortmark, registry
from rsched.scheduling import pause

from . import instance


def cmd_abort(args: argparse.Namespace) -> int:
    """Abort `<slug>` (its newest active run) or `<slug>:<ts>` (that run).

    Only an active run is signalled: a finished run's status keeps the pid it ran under, and the
    OS hands pids out again.
    """
    server = instance.load_server()
    slug, ts = args.run_id, ""
    if ":" in args.run_id:
        try:
            slug, ts = parse_run_id(args.run_id)
        except ValueError as exc:
            print(f"error: {exc} — expected <slug> or <slug>:<YYYYMMDD-HHMMSS>",
                  file=sys.stderr)
            return 2
    runs = [r for r in registry.run_index(instance.run_owner_dir(server, slug), slug)
            if not ts or r.ts == ts]
    run = next((r for r in runs if r.state in registry.ACTIVE_STATES), None)
    if run is None:
        print(f"run {args.run_id} is not active ({runs[0].state})" if ts and runs
              else f"no active run for {args.run_id}", file=sys.stderr)
        return 1
    # Say who before signalling: a signal carries no sender, and the run's close-out reads this
    # to name the actor.
    abortmark.write(run.dir, actor="user", reason="`rsched abort` at the command line",
                    pid=run.pid)
    ok = asyncio.run(abort_process(run.pid, run.pid_started))
    print(f"abort {'sent' if ok else 'failed — process not found'} for {run.run_id}",
          file=sys.stderr)
    return 0 if ok else 1


def active_runs(server: ServerConfig, *, include_parked: bool = True) -> list[str]:
    """Every run claiming to be alive across all homes, read off disk — a dead pid still
    claiming `running` included, since a drain must not report quiet over an open orphan.

    `include_parked=False` drops the runs parked on a person.
    """
    skip = () if include_parked else restart.PARKED
    return sorted(run.run_id
                  for home in registry.all_homes(server)
                  for info in registry.scan(server, home).values()
                  for run in info.runs
                  if run.state in registry.ACTIVE_STATES and run.state not in skip)


def cmd_drain(args: argparse.Namespace) -> int:
    """Pause scheduling and wait for in-flight runs; 0 when quiet, 1 on timeout.

    The pause is left in place either way: the deploy is still to come, and resuming here would
    hand the next fires to the process about to be replaced. `--resume` lifts it afterwards.
    """
    server = instance.load_server()
    if args.resume:
        pause.set_paused(server, False)
        print("scheduling resumed", file=sys.stderr)
        return 0
    pause.set_paused(server, True)
    deadline = time.monotonic() + args.timeout
    # A run parked on a person does no work and may stay parked for hours, so it is named on the
    # way out rather than waited for.
    while active := active_runs(server, include_parked=False):
        if time.monotonic() >= deadline:
            print(f"NOT drained after {args.timeout}s — still running: {', '.join(active)}",
                  file=sys.stderr)
            print("restarting now would interrupt these runs (they are re-opened at the next "
                  "boot, but their in-flight children are lost)", file=sys.stderr)
            return 1
        print(f"waiting for {len(active)} run(s): {', '.join(active)}", file=sys.stderr)
        time.sleep(args.poll)
    print("drained: nothing is running — scheduling stays paused until "
          "`rsched drain --resume`", file=sys.stderr)
    if parked := active_runs(server):
        print(f"not waited for (parked on a person, doing no work): {', '.join(parked)}"
              "\nthe restart re-opens them at the next boot (daemon/reap/reap_resume.py)",
              file=sys.stderr)
    return 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `abort` and `drain`."""
    abort = sub.add_parser("abort", help="abort a run: rsched abort <slug>[:<ts>]")
    abort.add_argument("run_id")
    abort.set_defaults(fn=cmd_abort)

    drain = sub.add_parser("drain", help="pause scheduling and wait for in-flight runs, so a "
                                         "deploy restart interrupts nothing (F746)")
    drain.add_argument("--timeout", type=int, default=1800,
                       help="seconds to wait before giving up (default 1800); exit 1 names what "
                            "is still running, so `rsched drain && docker compose up -d` stops")
    drain.add_argument("--poll", type=int, default=15,
                       help="seconds between checks (default 15)")
    drain.add_argument("--resume", action="store_true",
                       help="lift the pause this command left in place, after the deploy")
    drain.set_defaults(fn=cmd_drain)
