"""`rsched reports --wrongly-settled`: the report-ledger rows someone other than the owner
disposed of. A read: no row re-opens and no verdict changes.
"""

from __future__ import annotations

import argparse
import json
import sys

from rsched.messages.reports.ledger import read_reports, reports_path
from rsched.messages.reports.threads import disposed_by_non_owner

from . import instance


def cmd_reports(args: argparse.Namespace) -> int:
    """Print each such row's id, date, sender and title, and who disposed of it."""
    server = instance.load_server()
    found = disposed_by_non_owner(read_reports(reports_path(server.routines_home)))
    if args.json:
        print(json.dumps({"wrongly_settled": found, "count": len(found)}, indent=2))
        return 0
    for row in found:
        print(f"{row['id']:>6}  {row['ts'][:10]}  {row['sender']:<22}  {row['title']}")
        print(f"        disposed of by {row['disposed_by']} ({row['disposer']}) — owner: "
              f"{row['owner'] or 'nobody (never routed)'}")
    print(f"non-owner disposals: {len(found)}", file=sys.stderr)
    return 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `reports`."""
    parser = sub.add_parser("reports", help="read the report ledger")
    parser.add_argument("--wrongly-settled", action="store_true", required=True,
                        help="list the rows a NON-OWNER disposed of (D182/R3246): id, sender, "
                             "date, title — a READ, so no row re-opens")
    parser.add_argument("--json", action="store_true",
                        help="one JSON document instead of lines")
    parser.set_defaults(fn=cmd_reports)
