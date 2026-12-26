"""Who holds the pause: the record beside the sentinel, and what a doubt about it means."""

from __future__ import annotations

import pytest

from rsched.config import ServerConfig
from rsched.scheduling import pause
from run_builders import hammer


@pytest.fixture
def server(tmp_path) -> ServerConfig:
    return ServerConfig(routines_home=tmp_path / "routines")


def _record(server: ServerConfig):
    return server.routines_home / ".control" / "pause.holders.json"


def test_ownership_is_on_disk_so_a_new_daemon_reads_it(server):
    """The daemon that restarts under a drain is another process with another config object."""
    held = pause.hold(server, "drain")
    reborn = ServerConfig(routines_home=server.routines_home)
    assert pause.holders(reborn) == ["drain"]
    assert not pause.lifted_since(reborn, held.cycle)
    assert pause.release(reborn, "drain") and not pause.paused(server)


@pytest.mark.parametrize("text", ["", "{", "[]", '{"cycle": "another", "holders": ["drain"]}'])
def test_a_record_that_does_not_account_for_the_pause_leaves_it_the_operators(server, text):
    pause.hold(server, "drain")
    _record(server).write_text(text, encoding="utf-8")
    assert pause.holders(server) == ["operator"]
    assert not pause.release(server, "drain") and pause.paused(server)


def test_a_record_left_without_a_pause_holds_nothing(server):
    pause.hold(server, "drain")
    pause.sentinel_path(server).unlink()
    assert pause.holders(server) == []
    pause.set_paused(server, True)
    assert pause.holders(server) == ["operator"]


def test_the_operators_name_releases_nothing(server):
    pause.set_paused(server, True)
    assert not pause.release(server, "operator") and pause.paused(server)


def test_drains_that_come_and_go_at_once_lose_no_hold(server):
    pause.hold(server, "stays")
    cycle = pause.generation(server)

    def come_and_go(tag: int) -> None:
        for _ in range(20):
            pause.hold(server, f"t{tag}")
            assert pause.release(server, f"t{tag}")

    assert hammer(come_and_go) == []
    assert pause.holders(server) == ["stays"] and not pause.lifted_since(server, cycle)
