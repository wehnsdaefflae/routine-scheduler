"""`rsched postdeploy`: check the live instance after a deploy, and record what was found.

The after half of a deploy, `rsched drain` being the before half. It prints one line per check and
changes nothing on the instance but the one row it appends.
"""

from __future__ import annotations

import argparse
import sys

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl
from rsched.daemon import postdeploy_probe
from rsched.daemon.postdeploy import FAIL, RECORD_FILE, exit_code, record_row, summary_line

from . import instance


def cmd_postdeploy(args: argparse.Namespace) -> int:
    """Print the checklist and append its row; 1 only when a check FAILed."""
    server = instance.load_server("server config")
    url = args.url or f"http://127.0.0.1:{server.port}"
    source = "--url" if args.url else "config bind/port"
    checks, status = postdeploy_probe.run_checks(
        server, url, source, say=lambda line: print(line, file=sys.stderr, flush=True))
    for check in checks:
        print(check.line())
    print(summary_line(checks))
    if not args.no_record:
        path = server.routines_home / RECORD_FILE
        try:
            append_jsonl(path, record_row(now_iso(), url, status, checks))
            print(f"recorded: {path}", file=sys.stderr)
        except OSError as exc:          # the checks are the product; the record is best-effort
            print(f"NOT recorded ({path}): {exc}", file=sys.stderr)
    code = exit_code(checks)
    if code:
        print(f"exit {code}: act on the {FAIL} line(s) above before you walk away from this "
              "deploy", file=sys.stderr)
    return code


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `postdeploy`."""
    parser = sub.add_parser("postdeploy",
                            help="check the LIVE instance after a deploy: served build, backup "
                                 "freshness, state-path ownership — and record the session")
    parser.add_argument("--url", default="",
                        help="the instance to check (default: http://127.0.0.1:<config port>); "
                             "printed with every verdict, so a session can never be silently about "
                             "the wrong machine")
    parser.add_argument("--no-record", action="store_true",
                        help=f"print the checklist without appending to {RECORD_FILE}")
    parser.set_defaults(fn=cmd_postdeploy)
