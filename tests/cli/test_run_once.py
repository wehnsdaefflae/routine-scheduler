"""`rsched run-once`: exit 0 for an ok run, 1 for a failed one, 2 for a routine that is none; its
events are rendered as they happen, and `--model role=name` takes every role and nothing else.
"""

import pytest

from rsched.cli import main
from rsched.cli.run import parse_model_overrides
from scripted_endpoint import finish, write_file


def test_a_name_that_is_no_routine_is_a_usage_error(cli_server, capsys):
    assert main(["run-once", "missing", "--quiet"]) == 2
    assert "missing routine.yaml" in capsys.readouterr().err


def test_an_ok_run_exits_zero_and_its_events_are_shown(cli_server, make_routine, scripted, capsys):
    make_routine(slug="oncer")
    scripted([write_file("state/probe.txt", content="x", say="Probing the state dir."),
              finish(status="ok", summary="all done")])
    assert main(["run-once", "oncer"]) == 0
    captured = capsys.readouterr()
    assert "Probing the state dir." in captured.out
    assert "run dir:" in captured.err


def test_a_failed_run_exits_one(cli_server, make_routine, scripted):
    make_routine(slug="failer")
    scripted([finish(status="failed", summary="could not")])
    assert main(["run-once", "failer", "--quiet"]) == 1


def test_a_routine_set_to_the_machine_does_not_start(cli_server, make_routine, capsys):
    """No runner stands before this command, so the engine itself refuses, before a run exists."""
    d = make_routine(slug="contained")
    with (d / "routine.yaml").open("a", encoding="utf-8") as f:
        f.write("\nisolation: vm\n")
    assert main(["run-once", "contained", "--quiet"]) == 2
    assert "`isolation: vm`" in capsys.readouterr().err
    assert not list((d / "runs").glob("*"))


def test_a_model_override_names_any_role_and_the_last_one_wins():
    out = parse_model_overrides(["main=opus", "tool_call=fast", "uncensored=raw"])
    assert out == {"main": "opus", "tool_call": "fast", "uncensored": "raw"}
    assert parse_model_overrides([]) == {}
    assert parse_model_overrides(None) == {}
    assert parse_model_overrides(["main=a", "main=b"]) == {"main": "b"}


@pytest.mark.parametrize("bad", ["main", "=opus", "main=", "flavor=opus"])
def test_an_override_that_is_not_role_and_name_is_refused(bad):
    with pytest.raises(SystemExit):
        parse_model_overrides([bad])
