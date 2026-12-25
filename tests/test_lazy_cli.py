"""The engine process imports only what a run needs — the parser names every command without
importing its implementation, the chosen command's module is imported when it is chosen, and the
help listing renders from a static table whose lines must MATCH what each module's own
`add_parser` registers, so the stubs cannot drift from the real flags' help. The daemon pays the
old cost at every run and child spawn (`python -m rsched.cli engine-run`), which is why the
engine-run path is the pinned one.
"""

from __future__ import annotations

import argparse
import importlib
import subprocess
import sys
from pathlib import Path

from rsched.cli.parser import COMMANDS

SRC = Path(__file__).resolve().parents[1] / "src"


def test_the_engine_run_path_imports_no_other_subcommand_and_no_web() -> None:
    """The spawn the daemon pays for every run: neither rsched.web nor any command module other
    than its own (plus the shared instance/daemon/render helpers run.py itself imports) may
    load. An over-eager import here is paid hundreds of times a day."""
    probe = (
        "import sys\n"
        "import rsched.cli\n"
        "try:\n"
        "    rsched.cli.main(['engine-run', '--help'])\n"
        "except SystemExit:\n"
        "    pass\n"
        "assert 'rsched.web' not in sys.modules, 'rsched.web loaded on the engine-run path'\n"
        "own = {'parser', 'run', 'instance', 'daemon', 'render', '__main__'}\n"
        "others = [m for m in sys.modules if m.startswith('rsched.cli.')\n"
        "          and m.rsplit('.', 1)[-1] not in own]\n"
        "assert not others, 'other command modules loaded: ' + repr(others)\n"
    )
    env = {"PYTHONPATH": str(SRC)}
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                          timeout=120, check=False, env=env)
    assert done.returncode == 0, done.stderr


def test_the_listing_table_matches_what_each_module_really_registers() -> None:
    """Every command in the table, registered by its named module under the help line the table
    carries — read from each module's real `add_parser`, so a renamed command, a reworded help
    or a module that stopped registering a name reds here instead of drifting apart."""
    by_module: dict[str, list[str]] = {}
    for name, (module, _line) in COMMANDS.items():
        by_module.setdefault(module, []).append(name)
    for module, names in by_module.items():
        parser = argparse.ArgumentParser(prog="rsched")
        sub = parser.add_subparsers(dest="cmd", required=True)
        importlib.import_module(f"rsched.cli.{module}").add_parser(sub)
        assert sorted(sub.choices) == sorted(names), (
            f"rsched.cli.{module} registers {sorted(sub.choices)}, "
            f"the table says {sorted(names)}")
        for choice in sub._choices_actions:
            assert choice.help == COMMANDS[choice.dest][1], (
                f"{choice.dest}: the module's help line moved; update COMMANDS")


def test_an_unknown_command_still_names_every_choice() -> None:
    """argparse's invalid-choice error is the operator's listing too, and it must not shrink to
    whichever module happened to be imported."""
    probe = (
        "import rsched.cli\n"
        "rsched.cli.main(['no-such-command'])\n"
    )
    env = {"PYTHONPATH": str(SRC)}
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                          timeout=120, check=False, env=env)
    assert done.returncode == 2
    for name in COMMANDS:
        assert name in done.stderr, f"{name} missing from the invalid-choice listing"
