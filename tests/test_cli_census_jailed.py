"""`rsched census` run from a JAILED caller — the two ways it broke when it could not read
everything it walks. A sandboxed run (every routine, and the `shell` escape hatch inside one)
sees the server config as unreadable and `~/conversations` as listable-but-unreadable. Measured
from a run's own shell before these guards existed: `census --json > out.txt` wrote ONE diagnostic
line to stdout ahead of its document, so `json.load` raised at character 0 on 90 KB of otherwise
correct JSON — a `--json` flag is a promise the output is machine-readable, and it broke exactly
when the diagnostic mattered; then the command exited 1 with a bare `PermissionError` traceback
from `Path.iterdir()` on the conversations home, whose NAME is listable, so `is_dir()` passes and
the read raises. The second is the dangerous one: a reader that cannot distinguish "nothing there"
from "could not look" reports a clean census of a tree it never saw.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.cli import cli, cli_census


def _refusing_iterdir(blocked: Path):
    real = Path.iterdir

    def iterdir(self):
        if self == blocked:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    return iterdir


def _listable_but_unreadable(server) -> Path:
    """A home whose NAME this caller may stat while the read is refused — the jailed shape, which
    needs the directory to EXIST so `is_dir()` passes and only `iterdir()` raises."""
    home = server.conversations_home
    home.mkdir(parents=True, exist_ok=True)
    return home


def test_a_config_problem_goes_to_stderr_so_the_json_stays_parseable(cli_server, make_routine,
                                                                    monkeypatch, capsys):
    make_routine(slug="alpha")
    monkeypatch.setattr(cli_census, "load_server_config",
                        lambda: (cli_server, ["/home/mark/.config/x.yaml: unreadable"]))
    assert cli.main(["census", "--json", "--days", "30"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["days"] == 30, "the diagnostic must not sit in front of it"
    assert "unreadable" in captured.err


def test_the_human_form_still_shows_the_problem(cli_server, make_routine, monkeypatch, capsys):
    make_routine(slug="alpha")
    monkeypatch.setattr(cli_census, "load_server_config",
                        lambda: (cli_server, ["/home/mark/.config/x.yaml: unreadable"]))
    assert cli.main(["census"]) == 0
    captured = capsys.readouterr()
    assert "unreadable" in captured.err
    assert "action_kinds:" in captured.out


def test_a_home_that_cannot_be_listed_is_reported_not_crashed_on(cli_server, make_routine):
    """`is_dir()` passes on a name the caller may stat but not read and `iterdir()` then raises,
    so the census must survive it AND say so: the count it returns describes the homes it could
    actually walk, and a silently skipped home is indistinguishable from an empty one."""
    make_routine(slug="alpha")
    unreadable = _listable_but_unreadable(cli_server)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "iterdir", _refusing_iterdir(unreadable))
        doc = cli_census.census(cli_server, 30)
    assert doc["configs"] >= 1, "the readable homes are still counted"
    assert str(unreadable) in " ".join(doc["unreadable"]), (
        "a home it could not walk has to be named in the document, not dropped")


def test_the_cli_exits_zero_and_names_the_unreadable_home(cli_server, make_routine, capsys):
    make_routine(slug="alpha")
    unreadable = _listable_but_unreadable(cli_server)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "iterdir", _refusing_iterdir(unreadable))
        assert cli.main(["census", "--json"]) == 0
        captured = capsys.readouterr()
    assert str(unreadable) in json.loads(captured.out)["unreadable"][0]
    assert "could not be read" in captured.err
