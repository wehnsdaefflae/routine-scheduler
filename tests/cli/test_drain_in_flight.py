"""Which runs `rsched drain` waits for: any run at work, in all three homes, and never one parked
on a person, which it names because the restart will interrupt it. The pause it sets outlasts it.
"""

from __future__ import annotations

import pytest

from rsched.cli import live_runs, main
from rsched.daemon import restart
from rsched.scheduling import pause
from run_builders import mk_run

TS = "20260701-070000"


@pytest.fixture
def running(make_routine):
    """Add a routine with one run in `state`."""
    def add(slug: str, state: str = "running") -> str:
        mk_run(make_routine(slug=slug), TS, state, pid=999999)
        return f"{slug}:{TS}"
    return add


def _drain(*words: str) -> int:
    return main(["drain", "--timeout", "0", "--poll", "0", *words])


def test_a_run_at_work_fails_the_drain_and_the_pause_stays(cli_server, running, capsys):
    """Non-zero, so that `rsched drain && docker compose up -d` stops, and nothing new starts
    while the person deploying decides."""
    busy = running("busy")
    assert _drain() == 1
    assert busy in capsys.readouterr().err
    assert pause.paused(cli_server)


def test_a_quiet_instance_stays_paused_until_the_deploy_resumes_it(cli_server, make_routine):
    """The replacement process reads the same sentinel, so no fire slips in before it."""
    make_routine(slug="idle")
    assert _drain() == 0
    assert pause.paused(cli_server)
    assert main(["drain", "--resume"]) == 0
    assert not pause.paused(cli_server)


@pytest.mark.parametrize("home", ["conversations_home", "background_home"])
def test_a_run_outside_the_routines_home_is_in_flight_too(cli_server, home):
    talking = getattr(cli_server, home) / "chatty"
    (talking / "state").mkdir(parents=True)
    (talking / "main.md").write_text("# conversation\n", encoding="utf-8")
    (talking / "routine.yaml").write_text(
        "slug: chatty\ndescription: a conversation\nschedule:\n  cron: ''\n", encoding="utf-8")
    mk_run(talking, TS, "running", pid=999999)
    assert live_runs.active_runs(cli_server) == [f"chatty:{TS}"]


@pytest.mark.parametrize("state", ["waiting_user", "paused"])
def test_a_run_parked_on_a_person_does_not_hold_the_drain_and_is_named(cli_server, running, state,
                                                                       capsys):
    parked = running("parked", state)
    assert _drain() == 0
    assert parked in capsys.readouterr().err


def test_a_run_at_work_beside_a_parked_one_still_holds_the_drain(cli_server, running):
    busy = running("busy")
    running("parked", "paused")
    assert _drain() == 1
    assert live_runs.active_runs(cli_server, include_parked=False) == [busy]


def test_the_daemons_own_restart_still_counts_a_parked_run(cli_server, running):
    """A restart never fires out from under a dialogue, and the Settings restart reads the same
    count, so leaving parked runs out is asked for and never the default."""
    parked = running("parked", "waiting_user")
    assert live_runs.active_runs(cli_server) == [parked]
    assert live_runs.active_runs(cli_server, include_parked=False) == []
    assert restart.restart_action(True, ["waiting_user"], True) == "defer"
