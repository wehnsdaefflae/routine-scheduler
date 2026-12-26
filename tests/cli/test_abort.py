"""`rsched abort` signals an active run and nothing else, and says why when it signals nothing."""

import subprocess

import pytest

from rsched.cli import main
from run_builders import mk_run

TS = "20260716-200000"


def test_a_routine_with_no_active_run_and_a_dead_process_are_both_failures(cli_server,
                                                                           make_routine, capsys):
    d = make_routine(slug="abortee")
    assert main(["abort", "abortee"]) == 1
    assert "no active run" in capsys.readouterr().err

    mk_run(d, TS, "running", pid=999_999_999)
    assert main(["abort", "abortee"]) == 1
    assert f"abortee:{TS}" in capsys.readouterr().err


@pytest.mark.slow     # waits for a real process, which must survive the call
def test_a_finished_runs_pid_is_never_signalled(cli_server, make_routine, capsys):
    """Its status keeps the pid it ran under, and the OS hands pids out again: the stranger
    stands in for the process holding it now. It ends when its input does."""
    with subprocess.Popen(["cat"], stdin=subprocess.PIPE, start_new_session=True) as stranger:
        mk_run(make_routine(slug="done"), TS, "finished", outcome="ok", pid=stranger.pid)
        assert main(["abort", f"done:{TS}"]) == 1
        assert "not active" in capsys.readouterr().err
        assert stranger.stdin is not None
        stranger.stdin.close()
        assert stranger.wait(timeout=30) == 0       # it ended by itself, not by a signal


def test_a_malformed_run_id_is_a_usage_error(cli_server, capsys):
    assert main(["abort", "abortee:yesterday"]) == 2
    err = capsys.readouterr().err
    assert "malformed run id" in err and "Traceback" not in err
