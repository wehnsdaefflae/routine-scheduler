"""A cold read costs neither the event loop nor every request: the homes are scanned on a thread, and
a routine's config is parsed again only once its files changed.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from rsched.daemon.events import EventBus
from rsched.daemon.scheduler import Scheduler
from rsched.runs import registry
from rsched.web.files import servable
from run_builders import FakeRunner, mk_run
from servers import authed_client, make_test_server


async def test_every_home_is_first_scanned_off_the_loop_at_boot(tmp_path, monkeypatch):
    with authed_client(make_test_server(tmp_path)) as c:
        server = c.app.state.server
        seen: list[tuple[Path | None, bool]] = []
        real = registry.scan

        def recording(srv, home=None):
            seen.append((home, threading.current_thread() is threading.main_thread()))
            return real(srv, home)

        monkeypatch.setattr(registry, "scan", recording)
        await Scheduler(server, FakeRunner(), EventBus())._boot()
    first: dict = {}
    for home, on_loop in seen:
        first.setdefault(home, on_loop)
    assert set(first) >= {None, server.conversations_home, server.background_home}
    assert not any(first.values()), f"a cold scan ran on the event loop: {seen}"


async def test_the_periodic_rescan_runs_off_the_loop(tmp_path, monkeypatch):
    with authed_client(make_test_server(tmp_path)) as c:
        server = c.app.state.server
        sched = Scheduler(server, FakeRunner(), EventBus())
        threads: list[bool] = []
        monkeypatch.setattr(registry, "scan", lambda srv, home=None: threads.append(
            threading.current_thread() is threading.main_thread()) or {})
        loop = asyncio.get_running_loop()
        sched._last_scan = loop.time() - server.registry_rescan_s - 1
        await sched._tick_once(loop)
    assert threads == [False]


async def test_the_scheduler_says_when_its_boot_is_done(tmp_path):
    with authed_client(make_test_server(tmp_path)) as c:
        sched = Scheduler(c.app.state.server, FakeRunner(), EventBus())
        assert not sched.booted.is_set()
        await sched._boot()
        assert sched.booted.is_set()


def _count_loads(monkeypatch) -> list[Path]:
    loads: list[Path] = []
    real = registry.load_routine

    def counting(d):
        loads.append(Path(d))
        return real(d)

    monkeypatch.setattr(registry, "load_routine", counting)
    return loads


def test_load_config_rereads_only_when_its_files_change(make_routine, monkeypatch):
    routine_dir = make_routine(slug="cfgmemo")
    loads = _count_loads(monkeypatch)
    first, _ = registry.load_config(routine_dir)
    second, _ = registry.load_config(routine_dir)
    assert len(loads) == 1 and first == second and first is not second   # private copies
    path = routine_dir / "routine.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# touched\n", encoding="utf-8")
    registry.load_config(routine_dir)
    assert len(loads) == 2


def test_the_served_roots_read_the_memoized_config(api_client, make_routine, monkeypatch):
    client, _ = api_client
    routine_dir = make_routine(slug="rootsmemo")
    server = client.app.state.server
    servable.granted_roots(server, routine_dir)
    loads = _count_loads(monkeypatch)
    for _ in range(3):
        servable.granted_roots(server, routine_dir)
    assert loads == []


def test_the_run_detail_route_reads_the_memoized_config(api_client, make_routine, monkeypatch):
    client, _ = api_client
    routine_dir = make_routine(slug="detailmemo")
    mk_run(routine_dir, "20261121-130000", "finished")
    url = "/api/runs/detailmemo:20261121-130000"
    assert client.get(url).status_code == 200
    loads = _count_loads(monkeypatch)
    for _ in range(3):
        assert client.get(url).status_code == 200
    assert routine_dir not in loads
