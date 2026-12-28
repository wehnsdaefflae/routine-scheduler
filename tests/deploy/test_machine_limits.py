"""The time limits of the virtual machine's parts, held against each other: who waits, waits longer
than what it waits for takes at worst, so that it hears a reason and gives nobody up for one user."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
import yaml

from machine_guest_builders import REPO

from machine.broker import guest, lifecycle  # isort: skip
from machine.guest.supervisor import screens, system, users  # isort: skip
from machine.guest.supervisor.wire import RefusedError  # isort: skip
from rsched.web.machine import broker as console

_JOB, _ACCOUNT = system._JOB_TIMEOUT_S, system._ACCOUNT_TIMEOUT_S
_END_ALL = users.TERM_GRACE_S + users.KILL_WAIT_S
_CLOSE = _END_ALL + _JOB            # `Screen.close`
#: What each request takes the supervisor at worst, by what it does one after another.
_WORST = {
    "login": 2 * _ACCOUNT + system._LOGIN_TIMEOUT_S + _ACCOUNT,
    "mount_tree": _JOB,
    "update_tree": 5 * _JOB,    # a screen that is opening, a program's request, what is shown, goes, comes
    "end_user": 2 * _END_ALL + _JOB + _CLOSE,
    "unmount_tree": _JOB,
    "logoff": _JOB + 4 * _ACCOUNT,  # its account waits for another user's log-in that is undone
    "start_screen": screens.START_WAIT_S + screens._ACCEPT_WAIT_S + _CLOSE,
    "stop_screen": _JOB + _CLOSE,
    "connect_screen": screens._ACCEPT_WAIT_S,
}


def _limit(op: str) -> float:
    return guest.TIMEOUT_S.get(op, guest.DEFAULT_TIMEOUT_S)


@pytest.mark.parametrize("op", _WORST)
def test_the_supervisor_refuses_before_the_broker_gives_the_machine_up(op):
    assert _WORST[op] < _limit(op)


def test_an_account_command_that_hangs_is_a_refusal(monkeypatch):
    monkeypatch.setattr(system, "_ACCOUNT_TIMEOUT_S", 0.2)
    with pytest.raises(RefusedError, match=r"0\.2 s"):
        system._run(sys.executable, "-c", "import time; time.sleep(30)")


def test_the_protocol_states_the_brokers_limits():
    text = " ".join((REPO / "deploy/machine/PROTOCOL.md").read_text(encoding="utf-8").split())
    said = re.search(r"The broker waits (.*?) s to anything else", text)
    assert said is not None
    *named, rest = re.split(r"(?=\b\d+ s (?:for|to)\b)|, (?=\d+$)", said[1])
    found = {op: int(part.split()[0]) for part in named if part
             for op in re.findall(r"`(\w+)`", part)}
    assert (found, int(rest)) == (guest.TIMEOUT_S, guest.DEFAULT_TIMEOUT_S)


def test_the_console_waits_for_what_the_broker_waits_for():
    assert _limit("start_screen") + _limit("stop_screen") < console.END_TIMEOUT_S
    assert (lifecycle.MEMORY_WAIT_S + lifecycle.BOOT_TIMEOUT_S + sum(
        map(_limit, ("login", "mount_tree", "start_screen")))) < console.OPEN_TIMEOUT_S


def test_the_container_is_stopped_later_than_a_silent_guest_is_given_up():
    compose = yaml.safe_load((Path(REPO) / "docker-compose.yml").read_text(encoding="utf-8"))
    grace = int(str(compose["services"]["machine"]["stop_grace_period"]).removesuffix("s"))
    assert grace >= _limit("end_user") + 30
