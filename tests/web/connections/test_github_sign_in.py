"""Signing `gh` in from the console by GitHub's device flow: the one-time code survives a reload, the
device code never leaves the server, and a `gh` that hangs reads as "not connected".
"""

from __future__ import annotations

import subprocess
import time

import pytest

from rsched.connections import github
from run_builders import hammer

FLOW = {"device_code": "dc-secret", "client_id": "cid", "user_code": "WXYZ-1234",
        "verification_uri": "https://github.com/login/device", "interval": 5}


@pytest.fixture
def client(api_client, monkeypatch):
    """The client, over an empty flow table and a GitHub that must not be called."""
    c, _ = api_client
    monkeypatch.setattr(github, "_device_flows", {})

    def called(*_a, **_kw):
        raise AssertionError("github.com was called")

    monkeypatch.setattr(github.httpx, "post", called)
    return c


def test_a_pending_flow_is_resumed_by_its_id(client):
    """The page keeps the id in its address, so a reload does not lose the code the user is
    typing in elsewhere."""
    github._remember("fl", {**FLOW, "expires_at": time.time() + 300})
    body = client.get("/api/settings/github/device-flow/fl").json()
    assert (body["user_code"], body["verification_uri"]) == ("WXYZ-1234", FLOW["verification_uri"])
    assert 0 < body["expires_in"] <= 300
    assert "dc-secret" not in str(body)


@pytest.mark.parametrize("flow_id", ["nope", "expired"])
def test_an_unknown_or_expired_flow_is_gone_and_asks_github_nothing(client, flow_id):
    github._device_flows["expired"] = {**FLOW, "expires_at": time.time() - 1}
    assert client.get(f"/api/settings/github/device-flow/{flow_id}").status_code == 404
    assert client.post("/api/settings/github/device-poll",
                       json={"flow_id": flow_id}).status_code == 404
    assert flow_id not in github._device_flows


def test_a_gh_that_does_not_answer_reads_as_not_connected(client, monkeypatch):
    """`gh` asks github.com who is signed in; a slow network may not break the settings page."""
    monkeypatch.setattr(github.shutil, "which", lambda _name: "/usr/bin/gh")

    def hang(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(github.subprocess, "run", hang)
    r = client.get("/api/settings/github")
    assert r.status_code == 200, r.text
    assert (r.json()["gh"], r.json()["connected"]) == (True, False)


def test_concurrent_requests_share_the_device_flows_safely(monkeypatch):
    """A start prunes the table while a poll pops from it on another worker thread. The pending
    flows make each prune long enough to be interrupted."""
    waiting = {f"waiting-{n}": {"expires_at": float("inf")} for n in range(200)}
    monkeypatch.setattr(github, "_device_flows", dict(waiting))

    def churn(tag: int) -> None:
        for i in range(300):
            github._remember(f"{tag}-{i}", {"expires_at": 0})
            github._pending(f"{tag}-{i - 1}")
            github._forget(f"{tag}-{i}")

    assert hammer(churn) == []
    assert github._device_flows == waiting
