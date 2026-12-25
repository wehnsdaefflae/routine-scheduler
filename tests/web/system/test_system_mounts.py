"""How `web/system` is mounted: its one router behind the bearer, the console's root files and the
event socket apart from it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from rsched.web.app import create_app
from servers import make_test_server


@pytest.fixture
def anonymous(tmp_path):
    with TestClient(create_app(make_test_server(tmp_path), with_scheduler=False)) as c:
        yield c


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/api/status"), ("POST", "/api/setup/complete"), ("POST", "/api/stream-ticket"),
    ("GET", "/api/llm-tasks"), ("GET", "/api/push"), ("POST", "/api/push/test"),
    ("GET", "/api/desktops"), ("GET", "/api/credential-names"), ("GET", "/api/credential-screen"),
    ("GET", "/api/fs/list"), ("GET", "/api/debug/threads"), ("GET", "/api/debug/slow"),
])
def test_every_system_route_needs_the_bearer(anonymous, method, path):
    assert anonymous.request(method, path).status_code == 401


@pytest.mark.parametrize("path", ["/", "/sw.js", "/manifest.webmanifest"])
def test_the_console_loads_before_it_holds_a_token(anonymous, path):
    assert anonymous.get(path).status_code == 200


def test_the_event_socket_is_refused_without_a_ticket(anonymous):
    with pytest.raises(WebSocketDisconnect) as refused, \
            anonymous.websocket_connect("/api/events") as ws:
        ws.receive_text()
    assert refused.value.code == 1008
