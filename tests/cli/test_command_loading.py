"""The parser names every command and imports only the chosen one: an engine process imports what
a run needs and nothing else, the listing is a static table that must match what each module
registers, and `--` before the command changes nothing.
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

SRC = Path(__file__).resolve().parents[2] / "src"

#: What the engine-run path may import of `rsched.cli` itself: the parser, the command, the
#: config seam and the event renderer. A command module that is not `run` here means the parser
#: imported something it was not asked for.
ENGINE_RUN_CLI_MODULES = {"parser", "run", "instance", "render", "__main__"}

#: A RATCHET on the whole import cost of that path, in `rsched` modules, with a little slack:
#: the allowlist above says nothing about a heavy import added INSIDE `run.py`. Shrink it when
#: the number shrinks; a rise needs a reason in the commit that raises it. RAISED 495 -> 496 for
#: `engine.models.effortswap`: a side field's module is imported by `engine.actions.sidefields`,
#: which this path loads to know what a turn's action may carry, so each new side field costs
#: exactly one module here.
ENGINE_RUN_MODULE_CEILING = 496


def _rsched(probe: str, home: Path) -> subprocess.CompletedProcess[str]:
    """Run `probe` in a fresh interpreter whose HOME is `home`. A command that reads the
    server config or the routine homes finds them under `~`, and a child given no HOME of its
    own reads the instance of whoever runs the suite."""
    env = {"PYTHONPATH": str(SRC), "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")}
    return subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                          timeout=120, check=False, env=env)


@pytest.mark.slow     # waits for a fresh interpreter importing the engine
def test_the_engine_run_path_imports_no_other_subcommand_and_no_web(tmp_path: Path) -> None:
    """The daemon pays this import at every run and child start. The allowlist says nothing about a
    heavy import added inside run.py, so the whole count has a ceiling too."""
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


def test_the_listing_table_matches_what_each_module_really_registers() -> None:
    """Read from each module's real `add_parser`, so a renamed command or a reworded help reds
    here."""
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


def test_the_listing_order_never_depends_on_which_command_was_chosen(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Registering the chosen command's parser out of table order would reorder `--help` and the
    invalid-choice error for that one call; the order is read at the moment `main` parses."""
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


@pytest.mark.parametrize("command", sorted(COMMANDS))
def test_the_end_of_options_separator_still_reaches_the_real_command(command, capsys):
    """`--` is argparse's end-of-options marker, not a flag. Read as one it reaches a help-only
    stub, whose help has the same usage line, so the help texts are compared whole."""
    said = []
    for words in ([command, "--help"], ["--", command, "--help"]):
        with pytest.raises(SystemExit) as done:
            parser_mod.main(words)
        assert done.value.code == 0
        said.append(capsys.readouterr().out)
    assert said[0] == said[1]


@pytest.mark.slow     # waits for a fresh interpreter running the command
def test_a_separated_command_runs_against_the_instance_under_its_own_home(tmp_path: Path) -> None:
    """A stub leaves argparse's namespace with no `fn`, and the process dies; the server config
    the real command looks for is the one under the HOME the child was given."""
    done = _rsched("import rsched.cli\n"
                   "raise SystemExit(rsched.cli.main(['--', 'validate']))\n", tmp_path)
    looked_for = tmp_path / ".config" / "routine-scheduler" / "config.yaml"
    assert "AttributeError" not in done.stderr, done.stderr
    assert f"server config: {looked_for}: not found" in done.stdout + done.stderr


def test_an_unknown_command_still_names_every_choice(capsys) -> None:
    """The invalid-choice error is a listing too, not only of what happened to be imported."""
    with pytest.raises(SystemExit) as done:
        parser_mod.main(["no-such-command"])
    assert done.value.code == 2
    said = capsys.readouterr().err
    assert [name for name in COMMANDS if name not in said] == []
