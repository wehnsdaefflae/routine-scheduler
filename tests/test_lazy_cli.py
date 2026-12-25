"""The engine process imports only what a run needs — the parser names every command without
importing its implementation, the chosen command's module is imported when it is chosen, and the
help listing renders from a static table whose lines must MATCH what each module's own
`add_parser` registers, so the stubs cannot drift from the real flags' help. The daemon pays the
import cost at every run and child spawn (`python -m rsched.cli engine-run`), which is why the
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

#: A RATCHET on the whole import cost of that path, in `rsched` modules, with a little slack:
#: the allowlist above says nothing about a heavy import added INSIDE `run.py`. Shrink it when
#: the number shrinks; a rise needs a reason in the commit that raises it.
ENGINE_RUN_MODULE_CEILING = 475


def _rsched(probe: str, home: Path) -> subprocess.CompletedProcess[str]:
    """Run `probe` in a fresh interpreter whose HOME is `home`. A command that reads the
    server config or the routine homes finds them under `~`, and a child given no HOME of its
    own reads the instance of whoever runs the suite."""
    env = {"PYTHONPATH": str(SRC), "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")}
    return subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                          timeout=120, check=False, env=env)


def test_the_engine_run_path_imports_no_other_subcommand_and_no_web(tmp_path: Path) -> None:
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
    done = _rsched(probe, tmp_path)
    assert done.returncode == 0, done.stderr


def test_one_commands_logging_format_costs_no_other_commands_module() -> None:
    """`run.py` importing `daemon.py` for one constant would pull the daemon's modules into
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
def test_the_end_of_options_separator_still_dispatches(command: str, tmp_path: Path) -> None:
    """`--` is argparse's end-of-options marker, not a flag: `rsched -- validate` dispatches to
    validate. Reading it as a flag reaches a help-only stub — whose own help prints the same
    `usage: rsched <command>` line, so the HELP TEXTS are compared whole: the stub carries none
    of the command's flags."""
    probe = (
        "import rsched.cli\n"
        f"rsched.cli.main([{command!r}, '--help'])\n"
    )
    separated = (
        "import rsched.cli\n"
        f"rsched.cli.main(['--', {command!r}, '--help'])\n"
    )
    direct = _rsched(probe, tmp_path)
    after = _rsched(separated, tmp_path)
    assert after.returncode == direct.returncode == 0, after.stderr
    assert after.stdout == direct.stdout, (
        f"`rsched -- {command} --help` rendered a different parser than "
        f"`rsched {command} --help`:\n{after.stdout}\n---\n{direct.stdout}")


@pytest.mark.parametrize("command", ["validate", "reports"])
def test_a_separated_command_runs_rather_than_dying_on_a_stub(command: str,
                                                              tmp_path: Path) -> None:
    """Without `--help` to hide it: dispatching to a help-only stub leaves argparse's namespace
    with no `fn`, so the process dies with an AttributeError."""
    probe = (
        "import rsched.cli\n"
        f"raise SystemExit(rsched.cli.main(['--', {command!r}]))\n"
    )
    done = _rsched(probe, tmp_path)
    assert "AttributeError" not in done.stderr, done.stderr
    assert "has no attribute 'fn'" not in done.stderr, done.stderr


def test_a_spawned_command_reads_the_instance_under_its_own_home(tmp_path: Path) -> None:
    """`validate` really runs here, so what it validates must be this test's: the server config
    it looks for is the one under the HOME the child was given, which holds none."""
    probe = (
        "import rsched.cli\n"
        "raise SystemExit(rsched.cli.main(['--', 'validate']))\n"
    )
    done = _rsched(probe, tmp_path)
    looked_for = tmp_path / ".config" / "routine-scheduler" / "config.yaml"
    assert f"server config: {looked_for}: not found" in done.stdout + done.stderr


def test_the_listing_order_never_depends_on_which_command_was_chosen(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The stubs promise a listing that does not move. Registering the chosen command's real
    parser out of table order would reorder `--help` and the invalid-choice error for that one
    invocation, so the order is read off the parser `main` itself builds, at the moment it
    parses."""
    orders = []

    class _BuiltError(Exception):
        """Stops `main` once its parser is complete."""

    def built(parser: argparse.ArgumentParser, *_args: object) -> None:
        [sub] = [action for action in parser._actions
                 if isinstance(action, argparse._SubParsersAction)]
        orders.append(list(sub.choices))
        raise _BuiltError

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", built)
    chosen = ([], ["validate"], ["census"], ["run-once"], ["scaffold"], ["nosuch"],
              ["--", "lint"])
    for words in chosen:
        with pytest.raises(_BuiltError):
            parser_mod.main(list(words))
    assert orders == [list(COMMANDS)] * len(chosen), orders


def test_an_unknown_command_still_names_every_choice(tmp_path: Path) -> None:
    """argparse's invalid-choice error is the operator's listing too, and it must not shrink to
    whichever module happened to be imported."""
    probe = (
        "import rsched.cli\n"
        "rsched.cli.main(['no-such-command'])\n"
    )
    done = _rsched(probe, tmp_path)
    assert done.returncode == 2
    for name in COMMANDS:
        assert name in done.stderr, f"{name} missing from the invalid-choice listing"
