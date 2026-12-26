"""What runs beside the served app: which background tasks a start launches, and a shutdown that
finishes although one of them has died.
"""

from __future__ import annotations

from rsched.readmodels import warmer
from rsched.readmodels.search import maintainer
from rsched.web import lifespan
from servers import authed_client, make_test_server


def test_a_dead_background_task_does_not_fail_the_shutdown(tmp_path, monkeypatch):
    """Awaited again at the exit, its exception would leave every task after it running into a
    closing loop."""
    async def crashes(_index):
        raise RuntimeError("the search maintainer died")

    closed = []
    close_pools = lifespan._close_pools
    monkeypatch.setattr(maintainer, "maintain", crashes)
    monkeypatch.setattr(lifespan, "_close_pools", lambda app: (closed.append(app),
                                                               close_pools(app)))
    with authed_client(make_test_server(tmp_path)) as client:
        assert client.get("/api/status").status_code == 200
    assert closed == [client.app]


def test_an_app_without_the_scheduler_starts_no_warmer(tmp_path, monkeypatch):
    """It would compute the fleet's read models for a console nobody has open."""
    started: list[object] = []

    async def record(server, bus, **_kwargs):
        started.append(server)

    monkeypatch.setattr(warmer, "bus_listener", record)
    with authed_client(make_test_server(tmp_path)) as client:
        assert client.get("/api/status").status_code == 200
    assert started == []
