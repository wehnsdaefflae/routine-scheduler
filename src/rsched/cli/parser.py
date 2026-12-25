"""The `rsched` argument parser: every command named here, none of them imported until chosen.

Importing a command module costs its whole dependency tree, and the listing needs only each
command's name and help — so the table below carries those, in order, and the chosen command's
module is imported only once it is chosen. The daemon pays this at every `engine-run` spawn,
for every run and every child. A command's FLAGS still live beside its
body in its module's `add_parser`; `--help` and the unknown-command error render from help-only
stubs, byte-identical to the imported listing (pinned by the lazy-CLI tests).
"""

from __future__ import annotations

import argparse
import importlib
import sys

#: Every command, in listing order: name → (module under this package, the listing's help line).
#: One module may serve several commands (run-once and engine-run share one); it imports once.
COMMANDS: dict[str, tuple[str, str]] = {
    "run-once": ("run", "execute one routine run now, streaming events"),
    "engine-run": ("run", "internal: run a routine (spawned by the daemon)"),
    "validate": ("validate", "validate server config and routine.yaml files"),
    "daemon": ("daemon", "run the scheduler (systemd runs this)"),
    "abort": ("live_runs", "abort a run: rsched abort <slug>[:<ts>]"),
    "drain": ("live_runs", ("pause scheduling and wait for in-flight runs, so a deploy restart "
                           "interrupts nothing (F746)")),
    "postdeploy": ("postdeploy", ("check the LIVE instance after a deploy: served build, backup "
                                 "freshness, state-path ownership — and record the session")),
    "lint": ("library", "lint the workflow library + materialized workflows"),
    "scaffold": ("library", "create a routine dir from a library workflow"),
    "reports": ("reports", "read the report ledger"),
    "census": ("census", ("what this instance uses — and never uses — of its action kinds, "
                         "side fields, config keys and health events")),
    "gate-replay": ("gate_replay", ("replay reminder patterns and stage exit checks over a "
                                   "routine's archived runs and report what each would have "
                                   "done")),
    "rule-replay": ("rule_replay", ("re-decide past turns with a candidate rule text in force "
                                   "and report the held-in and held-out arms apart")),
    "judge-evals": ("judge_evals", ("collect, score and sample the claim judge's past calls "
                                   "(the judge eval set)")),
}


def _chosen(argv: list[str]) -> str | None:
    """The command `argv` names, or None — no token, a flag first, or an unknown word.

    `--` is argparse's END-OF-OPTIONS separator, not a flag: `rsched -- validate` dispatches to
    validate, so the word after it is the command. Every None path builds the full help-only
    listing, so what it renders never depends on this.
    """
    for word in argv:
        if word == "--":
            continue
        if not word.startswith("-"):
            return word if word in COMMANDS else None
        return None  # a flag before any command: -h/--help, or argparse's own error either way
    return None


def main(argv: list[str] | None = None) -> int:
    """Parse `argv` (the process's own by default), run the command and return its exit code."""
    words = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="rsched", description="LLM agent routine scheduler")
    sub = parser.add_subparsers(dest="cmd", required=True)
    choice = _chosen(words)
    chosen_module = COMMANDS[choice][0] if choice else None
    # Registered IN TABLE ORDER, each name at its own place: the chosen command's module is
    # imported when its first name comes up, and it registers every command it owns (one module
    # may own several). The listing and argparse's invalid-choice error therefore read the same
    # whichever command was chosen, which is what the help-only stubs promise.
    for name, (module, line) in COMMANDS.items():
        if name in sub.choices:
            continue                                  # its module registered it a moment ago
        if module == chosen_module:
            importlib.import_module(f".{module}", package=__package__).add_parser(sub)
        else:
            sub.add_parser(name, help=line)
    args = parser.parse_args(words)
    return args.fn(args)
