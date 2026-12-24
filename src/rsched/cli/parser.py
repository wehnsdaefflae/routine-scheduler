"""The `rsched` argument parser: every command joined under one program.

A command's flags live beside its body, in its own module's `add_parser`; `rsched --help` lists
the commands in the order they are added here.
"""

from __future__ import annotations

import argparse

from rsched.daemon import cli_postdeploy

from . import (
    census,
    daemon,
    gate_replay,
    judge_evals,
    library,
    live_runs,
    reports,
    rule_replay,
    run,
    validate,
)


def main(argv: list[str] | None = None) -> int:
    """Parse `argv` (the process's own by default), run the command and return its exit code."""
    parser = argparse.ArgumentParser(prog="rsched", description="LLM agent routine scheduler")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in (run, validate, daemon, live_runs, cli_postdeploy, library, reports,
                    census, gate_replay, rule_replay, judge_evals):
        command.add_parser(sub)
    args = parser.parse_args(argv)
    return args.fn(args)
