"""One builder per standing proposal: a second click while a slow materialize runs starts
nothing."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from helpers import PRODUCES
from rsched.engine.actions.create_routine.handler import handle_create_routine
from rsched.messages import pending
from servers import authed_client, seeded_server


@pytest.fixture
def server(tmp_path):
    return seeded_server(tmp_path)


@pytest.fixture
def sched_ctx(server, make_routine):
    d = make_routine(slug="routine-improver")
    return SimpleNamespace(server=server, depth=0,
                           routine=SimpleNamespace(slug="routine-improver", dir=d),
                           run_id="routine-improver:20260827-030000")


@pytest.fixture
def client(server, monkeypatch):
    """The description is a model call; no endpoint answers here."""
    monkeypatch.setattr("rsched.authoring.describe.generate_description",
                        lambda *a, **kw: "a description")
    with authed_client(server) as c:
        yield c


def _queue(sched_ctx, slug: str) -> None:
    handle_create_routine(sched_ctx, {"produces": PRODUCES, "target": slug, "name": slug.upper(),
                                      "prompt": "p", "workflow": "general-task"})


def test_a_reclick_while_the_description_is_generating_builds_nothing_twice(
        server, sched_ctx, client, monkeypatch):
    """The description is a model call that can take minutes while the browser reports a failed
    fetch. The slug's directory does not exist yet, so the ordinary conflict check cannot refuse
    the second click."""
    _queue(sched_ctx, "slowdesc")
    pid = client.get("/api/pending-creations").json()[0]["id"]
    asked = threading.Event()
    release = threading.Event()
    calls = []

    def slow_description(*a, **kw):
        calls.append(1)
        asked.set()
        assert release.wait(10), "the second request never answered"
        return "a description"

    monkeypatch.setattr("rsched.authoring.describe.generate_description", slow_description)
    first: list = []
    t = threading.Thread(target=lambda: first.append(
        client.post(f"/api/pending-creations/{pid}/materialize")))
    t.start()
    try:
        assert asked.wait(10), "the first request never reached the model call"
        second = client.post(f"/api/pending-creations/{pid}/materialize")
    finally:
        release.set()
        t.join(20)
    assert second.status_code == 409
    assert "already being created" in second.json()["detail"]
    assert first[0].status_code == 200 and first[0].json()["slug"] == "slowdesc"
    assert calls == [1], "the model was asked once, so only one creation ran"
    assert client.get("/api/pending-creations").json() == []


def test_the_hold_is_released_when_a_materialize_fails_so_a_retry_still_answers(
        server, sched_ctx, client, make_routine):
    """A retry of a proposal that failed has to reach the real refusal, not a builder that is
    gone."""
    _queue(sched_ctx, "taken")
    pid = client.get("/api/pending-creations").json()[0]["id"]
    make_routine(slug="taken")
    for _ in range(2):
        r = client.post(f"/api/pending-creations/{pid}/materialize")
        assert r.status_code == 409 and "already exists" in r.json()["detail"]
    assert pending.load(server.routines_home, pid)


def test_the_guard_refuses_only_the_same_proposal(server, sched_ctx, client):
    """Two proposals are two asks: holding one may never block building the other."""
    _queue(sched_ctx, "alpha")
    _queue(sched_ctx, "beta")
    ids = [rec["id"] for rec in client.get("/api/pending-creations").json()]
    with pending.materializing(ids[0]):
        assert client.post(f"/api/pending-creations/{ids[0]}/materialize").status_code == 409
        assert client.post(f"/api/pending-creations/{ids[1]}/materialize").status_code == 200
