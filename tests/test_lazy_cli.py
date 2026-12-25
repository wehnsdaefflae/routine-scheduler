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

import pytest

from rsched.cli import parser as parser_mod
from rsched.cli.parser import COMMANDS

SRC = Path(__file__).resolve().parents[1] / "src"


#: What the engine-run path may import of `rsched.cli` itself: the parser, the command, the
#: config seam and the event renderer. A command module that is not `run` here means the parser
#: imported something it was not asked for.
ENGINE_RUN_CLI_MODULES = {"parser", "run", "instance", "render", "__main__"}

#: A RATCHET on the whole import cost of that path, measured at 464 `rsched` modules with a
#: little slack. Without it the test passes while `run.py` grows a heavy new import — three
#: were added experimentally and nothing noticed. Shrink it when the number shrinks; a rise
#: needs a reason in the commit that raises it.
ENGINE_RUN_MODULE_CEILING = 475


def test_the_engine_run_path_imports_no_other_subcommand_and_no_web() -> None:
    """The spawn the daemon pays for every run: neither rsched.web nor any command module other
    than its own may load, and the whole `rsched` import count stays under its ceiling — the
    allowlist alone says nothing about a heavy import added INSIDE run.py."""
    probe = (
        "import sys\n"
        "import rsched.cli\n"
        "try:\n"
        "    rsched.cli.main(['engine-run', '--help'])\n"
        "except SystemExit:\n"
        "    pass\n"
        "assert 'rsched.web' not in sys.modules, 'rsched.web loaded on the engine-run path'\n"
        f"own = {ENGINE_RUN_CLI_MODULES!r}\n"
        "others = [m for m in sys.modules if m.startswith('rsched.cli.')\n"
        "          and m.rsplit('.', 1)[-1] not in own]\n"
        "assert not others, 'other command modules loaded: ' + repr(others)\n"
        "loaded = len([m for m in sys.modules if m.startswith('rsched')])\n"
        f"assert loaded <= {ENGINE_RUN_MODULE_CEILING}, (\n"
        "    'the engine-run path imports ' + str(loaded) + ' rsched modules, over the "
        f"ceiling of {ENGINE_RUN_MODULE_CEILING}')\n"
    )
    env = {"PYTHONPATH": str(SRC)}
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                          timeout=120, check=False, env=env)
    assert done.returncode == 0, done.stderr


def test_one_commands_logging_format_costs_no_other_commands_module() -> None:
    """`run.py` imported `daemon.py` for one constant, which pulled three more modules into
    every run and child spawn. A shared constant belongs with the seam every command already
    imports."""
    run_src = (SRC / "rsched/cli/run.py").read_text(encoding="utf-8")
    assert "from .daemon import" not in run_src
    assert "LOG_FORMAT" in (SRC / "rsched/cli/instance.py").read_text(encoding="utf-8")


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


@pytest.mark.parametrize("command", ["validate", "lint", "reports"])
def test_the_end_of_options_separator_still_dispatches(command: str) -> None:
    """`--` is argparse's end-of-options marker, not a flag: `rsched -- validate` dispatched to
    validate before the lazy table and must still. Reading it as a flag reaches a help-only stub
    — whose own help prints the same `usage: rsched <command>` line, so the HELP TEXTS are
    compared whole: the stub carries none of the command's flags, and a bare run past the stub
    dies on `'Namespace' object has no attribute 'fn'`."""
    probe = (
        "import rsched.cli\n"
        f"rsched.cli.main([{command!r}, '--help'])\n"
    )
    separated = (
        "import rsched.cli\n"
        f"rsched.cli.main(['--', {command!r}, '--help'])\n"
    )
    env = {"PYTHONPATH": str(SRC)}
    direct = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                            timeout=120, check=False, env=env)
    after = subprocess.run([sys.executable, "-c", separated], capture_output=True, text=True,
                           timeout=120, check=False, env=env)
    assert after.returncode == direct.returncode == 0, after.stderr
    assert after.stdout == direct.stdout, (
        f"`rsched -- {command} --help` rendered a different parser than "
        f"`rsched {command} --help`:\n{after.stdout}\n---\n{direct.stdout}")


@pytest.mark.parametrize("command", ["validate", "reports"])
def test_a_separated_command_runs_rather_than_dying_on_a_stub(command: str) -> None:
    """The regression itself, without `--help` to hide it: dispatching to a help-only stub left
    argparse's namespace with no `fn`, so the process died with an AttributeError."""
    probe = (
        "import rsched.cli\n"
        f"raise SystemExit(rsched.cli.main(['--', {command!r}]))\n"
    )
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                          timeout=120, check=False, env={"PYTHONPATH": str(SRC)})
    assert "AttributeError" not in done.stderr, done.stderr
    assert "has no attribute 'fn'" not in done.stderr, done.stderr


def test_the_listing_order_never_depends_on_which_command_was_chosen() -> None:
    """The stubs promise a listing that does not move. Registering the chosen command's real
    parser out of table order would reorder `--help` and the invalid-choice error for that one
    invocation — visible to a person, invisible to a test that only reads one of them."""
    orders = []
    for words in ([], ["validate"], ["census"], ["run-once"], ["nosuch"], ["--", "lint"]):
        parser = argparse.ArgumentParser(prog="rsched")
        sub = parser.add_subparsers(dest="cmd", required=True)
        choice = parser_mod._chosen(words)
        chosen_module = COMMANDS[choice][0] if choice else None
        for name, (module, line) in COMMANDS.items():
            if name in sub.choices:
                continue
            if module == chosen_module:
                importlib.import_module(f"rsched.cli.{module}").add_parser(sub)
            else:
                sub.add_parser(name, help=line)
        orders.append(list(sub.choices))
    assert all(order == list(COMMANDS) for order in orders), orders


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
