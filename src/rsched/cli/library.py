"""`rsched lint` and `rsched scaffold`: check the workflow library, and make a routine from it."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rsched.authoring.scaffold import scaffold
from rsched.core.paths import expand
from rsched.lint.library import lint_all

from . import instance


def cmd_lint(args: argparse.Namespace) -> int:
    """Print every library entry's lint verdict; 1 when any shown entry has a problem."""
    # a sandboxed caller names the library itself, because it cannot read the server config
    libraries_home = (expand(args.libraries_home) if args.libraries_home
                      else instance.load_server().libraries_home)
    bad = 0
    for name, problems in sorted(lint_all(libraries_home).items()):
        if args.target and args.target not in name:
            continue
        print(f"{name}: {'ok' if not problems else 'PROBLEMS'}")
        for problem in problems:
            print(f"  - {problem}")
        bad += len(problems)
    return 1 if bad else 0


def cmd_scaffold(args: argparse.Namespace) -> int:
    """Create a routine directory from a library workflow; 2 when the request is refused."""
    server = instance.load_server()
    try:
        path = scaffold(
            server, slug=args.slug, name=args.name or args.slug,
            instruction=Path(args.instruction_file).read_text(encoding="utf-8")
            if args.instruction_file
            else f"# Instruction\n\n(fill in) — scaffolded for {args.slug}",
            workflow_slug=args.workflow, cron=args.cron or "", tz=args.tz,
            description=args.description or "",
            tags=args.tag or None,
            fs_read_roots=args.read_root or None, fs_write_roots=args.write_root or None,
        )
    except (ValueError, KeyError, OSError) as exc:     # OSError: an unreadable instruction file
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"scaffolded: {path}", file=sys.stderr)
    return 0


def add_parser(sub: argparse._SubParsersAction) -> None:
    """Register `lint` and `scaffold`."""
    lint = sub.add_parser("lint", help="lint the workflow library + materialized workflows")
    lint.add_argument("target", nargs="?", help="limit to entries containing this string")
    lint.add_argument("--libraries-home", help="lint this library dir directly, skipping the "
                      "server-config load (lets sandboxed callers lint without ~/.config access)")
    lint.set_defaults(fn=cmd_lint)

    sc = sub.add_parser("scaffold", help="create a routine dir from a library workflow")
    sc.add_argument("slug")
    sc.add_argument("--workflow", required=True, help="library workflow slug")
    sc.add_argument("--cron", default="")
    sc.add_argument("--tz", default="")   # empty → the server's own zone at scaffold time
    sc.add_argument("--name", default="")
    sc.add_argument("--description", default="",
                    help="one-line description shown in the UI (defaults to name)")
    sc.add_argument("--instruction-file",
                    help="file whose content is the compile SEED "
                         "(decomposed into the stages, not persisted)")
    sc.add_argument("--tag", action="append", help="tag for filtering, e.g. meta (repeatable)")
    sc.add_argument("--read-root", action="append", help="extra fs read root (repeatable)")
    sc.add_argument("--write-root", action="append", help="extra fs write root (repeatable)")
    sc.set_defaults(fn=cmd_scaffold)
