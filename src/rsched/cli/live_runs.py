"""`rsched abort` and `rsched drain`: the commands that act on runs in flight.

`drain` quiesces the instance before a deploy restarts it. It runs before the restart because a
shutdown is bounded to seconds and a run lasts minutes to hours. It pauses scheduling and waits;
it never kills a run and never restarts anything, and its exit code lets `&&` stop the deploy.

`drain` is also the interface of tools outside this package, which call the command and import
nothing: its options, exit codes and `--json` keys are a contract (docs/contracts.md, Deploy).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time

from rsched.config import ServerConfig
from rsched.core.ids import parse_run_id
from rsched.daemon import restart
from rsched.daemon.engine_process import abort_process
from rsched.runs import abortmark, registry
from rsched.scheduling import pause

from . import instance

#: Who a drain is when it does not say: `rsched drain` and `rsched drain --resume` are a pair.
DEFAULT_HOLDER = "drain"

DRAIN_CONTRACT = """\
Pause scheduling and wait until no run is working. The pause stays until `--resume`.

exit codes:
  0  quiet; with --resume or --status: answered
  1  not quiet: runs still work after --timeout (named on stderr), or scheduling was resumed
     while this command waited
  2  usage error, nothing was done

--json prints one object on stdout:
  a drain              {"drained", "working", "parked", "paused_by", "was_paused"}
  --resume, --status   {"paused", "paused_by"}
Without that object the command did not answer, whatever the exit code: `docker exec` itself
exits 1 when the container is not running.
"""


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
    working, parked = _in_flight(server)
    return sorted(working + parked) if include_parked else working


def _in_flight(server: ServerConfig) -> tuple[list[str], list[str]]:
    """The active runs of one scan: those working, and those parked on a person."""
    working: list[str] = []
    parked: list[str] = []
    for home in registry.all_homes(server):
        for info in registry.scan(server, home).values():
            for run in info.runs:
                if run.state in registry.ACTIVE_STATES:
                    (parked if run.state in restart.PARKED else working).append(run.run_id)
    return sorted(working), sorted(parked)


def cmd_drain(args: argparse.Namespace) -> int:
    """Pause scheduling and wait for the working runs: 0 when quiet, 1 when not.

    The pause is left in place either way: the deploy is still to come, and resuming here would
    hand the next fires to the process about to be replaced. `--resume` lifts it afterwards.
    """
    server = instance.load_server()
    if args.resume:
        return _resume(server, args.holder, as_json=args.json)
    if args.status:
        print(_pause_line(server), file=sys.stderr)
        return _answer_pause(server, as_json=args.json)
    held = pause.hold(server, args.holder)
    working, parked = _wait_until_quiet(server, held.cycle, timeout=args.timeout, poll=args.poll)
    # Asked last: an answer of "drained" must not cover a pause that ended during the scan.
    lifted = pause.lifted_since(server, held.cycle)
    drained = not working and not lifted
    if lifted:
        print("NOT drained — scheduling was resumed while this drain waited, so new runs may "
              "start", file=sys.stderr)
    elif working:
        print(f"NOT drained after {args.timeout}s — still running: {', '.join(working)}",
              file=sys.stderr)
        print("restarting now would interrupt these runs (they are re-opened at the next "
              "boot, but their in-flight children are lost)", file=sys.stderr)
    else:
        print(f"drained: nothing is running — {_pause_line(server)}", file=sys.stderr)
        if parked:
            print(f"not waited for (parked on a person, doing no work): {', '.join(parked)}"
                  "\nthe restart re-opens them at the next boot (daemon/reap/resume.py)",
                  file=sys.stderr)
    if args.json:
        print(json.dumps({"drained": drained, "working": working, "parked": parked,
                          "paused_by": pause.holders(server), "was_paused": held.was_paused}))
    return 0 if drained else 1


def _wait_until_quiet(server: ServerConfig, cycle: str, *, timeout: int,
                      poll: int) -> tuple[list[str], list[str]]:
    """Wait until no run works, the time is up or the pause of `cycle` ended; the runs working
    and parked then. A run parked on a person may stay so for hours and is not waited for.
    """
    deadline = time.monotonic() + timeout
    while True:
        working, parked = _in_flight(server)
        if not working or time.monotonic() >= deadline or pause.lifted_since(server, cycle):
            return working, parked
        print(f"waiting for {len(working)} run(s): {', '.join(working)}", file=sys.stderr)
        time.sleep(poll)


def _resume(server: ServerConfig, holder: str, *, as_json: bool) -> int:
    """End this holder's part of the pause, and say what is left of it. Always 0: that somebody
    else keeps scheduling paused is an answer, not a failure.
    """
    if pause.release(server, holder):
        print(f"{holder} released its pause — {_pause_line(server)}" if pause.paused(server)
              else "scheduling resumed", file=sys.stderr)
    else:
        print(f"nothing to lift: {holder} holds no pause — {_pause_line(server)}",
              file=sys.stderr)
    return _answer_pause(server, as_json=as_json)


def _pause_line(server: ServerConfig) -> str:
    """Who holds the pause and what lifts it, in one line."""
    names = pause.holders(server)
    if not names:
        return "scheduling is not paused"
    if names == [pause.OPERATOR]:
        return ("scheduling was paused by the operator and stays paused until it is resumed in "
                "the console")
    commands = " and ".join(
        "`rsched drain --resume" + ("" if name == DEFAULT_HOLDER else f" --holder {name}") + "`"
        for name in names)
    return f"scheduling stays paused, held by {', '.join(names)}, until {commands}"


def _answer_pause(server: ServerConfig, *, as_json: bool) -> int:
    if as_json:
        names = pause.holders(server)
        print(json.dumps({"paused": bool(names), "paused_by": names}))
    return 0


def _holder(value: str) -> str:
    """A `--holder` value: one plain word, and never the operator's own name."""
    if value == pause.OPERATOR or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value):
        raise argparse.ArgumentTypeError(
            f"{value!r} — name the tool with letters, digits, '.', '_' and '-'; "
            f"{pause.OPERATOR!r} is taken")
    return value


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `abort` and `drain`."""
    abort = sub.add_parser("abort", help="abort a run: rsched abort <slug>[:<ts>]")
    abort.add_argument("run_id")
    abort.set_defaults(fn=cmd_abort)

    drain = sub.add_parser("drain", help="pause scheduling and wait for in-flight runs, so a "
                                         "deploy restart interrupts nothing",
                           description=DRAIN_CONTRACT,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
    drain.add_argument("--timeout", type=int, default=1800,
                       help="seconds to wait before giving up (default 1800); exit 1 names what "
                            "is still running, so `rsched drain && docker compose up -d` stops")
    drain.add_argument("--poll", type=int, default=15,
                       help="seconds between checks (default 15)")
    drain.add_argument("--holder", type=_holder, default=DEFAULT_HOLDER, metavar="NAME",
                       help=f"who drains (default {DEFAULT_HOLDER!r}); two tools that may drain "
                            "at once each need their own name, given again with --resume")
    drain.add_argument("--json", action="store_true",
                       help="print one JSON object on stdout at the end; progress stays on stderr")
    instead = drain.add_mutually_exclusive_group()
    instead.add_argument("--resume", action="store_true",
                         help="lift the pause this holder's drain left in place, after the deploy; "
                              "the operator's pause and another holder's stay")
    instead.add_argument("--status", action="store_true",
                         help="say who holds scheduling paused, and change nothing")
    drain.set_defaults(fn=cmd_drain)
