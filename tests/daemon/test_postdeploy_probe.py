"""What the deploy checklist reads from the instance: its status, with every kind of silence told
apart and only the kinds time can cure waited for; and the fallback chains of every routine.
"""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import yaml

from helpers import server_config
from rsched.config.models import EndpointConfig, ModelConfig
from rsched.daemon import postdeploy_probe


@pytest.fixture
def served():
    """Serve `body` with status `code` to every GET, on a port of its own: the base URL."""
    servers = []

    def make(code: int, body: bytes) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(code)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        servers.append(HTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=servers[-1].serve_forever, args=(0.01,), daemon=True).start()
        return f"http://127.0.0.1:{servers[-1].server_port}"

    yield make
    for server in servers:
        server.shutdown()
        server.server_close()


def test_a_status_payload_comes_back_with_no_why(served):
    url = served(200, json.dumps({"version": "0.563.0"}).encode())
    assert postdeploy_probe.read_status(url, "t") == ({"version": "0.563.0"}, "")


@pytest.mark.parametrize(("code", "body", "why"), [
    (401, b"", "auth"), (403, b"", "auth"), (500, b"boom", "server-error"),
    (200, b"<html>", "not-status"), (200, b"[1, 2]", "not-status"),
])
def test_each_answer_that_is_not_a_status_is_named(served, code, body, why):
    assert postdeploy_probe.read_status(served(code, body), "t") == (None, why)


def test_a_closed_port_is_refused_and_a_silent_one_is_a_timeout(monkeypatch):
    """Nothing listening, and listening but silent, are a dead instance and a busy one."""
    with socket.socket() as probe:              # a port that was free a moment ago
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]
    assert postdeploy_probe.read_status(f"http://127.0.0.1:{closed}", "t") == (None, "refused")

    monkeypatch.setattr(postdeploy_probe, "STATUS_TIMEOUT_S", 0.05)
    with socket.socket() as silent:             # accepts (the kernel's backlog), never answers
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        url = f"http://127.0.0.1:{silent.getsockname()[1]}"
        assert postdeploy_probe.read_status(url, "t") == (None, "timeout")


def test_a_url_with_no_scheme_is_bad_url_not_a_traceback():
    assert postdeploy_probe.read_status("127.0.0.1:8321", "t") == (None, "bad-url")


def test_a_busy_daemon_is_asked_again_until_it_answers(monkeypatch):
    answers = iter([(None, "timeout"), (None, "timeout"), ({"version": "0.563.0"}, "")])
    monkeypatch.setattr(postdeploy_probe, "read_status", lambda url, token: next(answers))
    monkeypatch.setattr(postdeploy_probe, "_sleep", lambda s: None)
    said = []

    status, why, attempts = postdeploy_probe.await_status("http://x", "t", 60, said.append)

    assert (status, why, attempts) == ({"version": "0.563.0"}, "", 3)
    assert len(said) == 2 and "timeout on attempt 1" in said[0]


@pytest.mark.parametrize("why", ["auth", "bad-url", "not-status", "unreachable"])
def test_an_answer_time_cannot_change_is_not_waited_for(monkeypatch, why):
    calls = []
    monkeypatch.setattr(postdeploy_probe, "read_status",
                        lambda url, token: calls.append(1) or (None, why))
    monkeypatch.setattr(postdeploy_probe, "_sleep", lambda s: pytest.fail("waited"))

    assert postdeploy_probe.await_status("http://x", "t", 60) == (None, why, 1)


def test_the_wait_is_bounded(monkeypatch):
    """A port that never answers is still the finding, reported after the wait."""
    clock = iter(range(0, 1000, 5))
    monkeypatch.setattr(postdeploy_probe.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(postdeploy_probe, "read_status", lambda url, token: (None, "refused"))
    monkeypatch.setattr(postdeploy_probe, "_sleep", lambda s: None)

    status, why, attempts = postdeploy_probe.await_status("http://x", "t", 30)

    assert (status, why) == (None, "refused") and 1 < attempts < 10


def test_no_wait_means_one_attempt(monkeypatch):
    monkeypatch.setattr(postdeploy_probe, "read_status", lambda url, token: (None, "timeout"))
    monkeypatch.setattr(postdeploy_probe, "_sleep", lambda s: pytest.fail("waited"))
    assert postdeploy_probe.await_status("http://x", "t", 0) == (None, "timeout", 1)


# ---- walking the routines ------------------------------------------------------------------


@pytest.fixture
def fleet(tmp_path):
    """A server with one model that can fail over to another endpoint and one that cannot, and a
    way to add a routine that runs on either."""
    endpoints = {name: EndpointConfig(name=name, kind="openai", base_url=f"https://{name}/v1",
                                      key_var=f"{name.upper()}_KEY") for name in ("near", "far")}
    models = {name: ModelConfig(name=name, endpoint=endpoint, model=f"v/{name}",
                                fallbacks=fallbacks)
              for name, endpoint, fallbacks in (("Lonely", "near", []), ("Elsewhere", "far", []),
                                                ("Paired", "near", ["Elsewhere"]))}
    server = server_config(models=models, endpoints=endpoints,
                           routines_home=tmp_path / "routines")

    def add(slug, model, *, enabled=True):
        path = server.routines_home / slug / "routine.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(yaml.safe_dump({
            "name": slug, "slug": slug, "description": slug, "enabled": enabled,
            "schedule": {"cron": "0 3 * * *", "tz": "Europe/Berlin"},
            "workflow": {"library_slug": "general-task"}, "models": {"main": model}}),
            encoding="utf-8")
        return path
    return server, add


def test_each_problem_names_its_routine_switched_off_or_not(fleet):
    """A routine switched on tomorrow runs on the chain it has today."""
    server, add = fleet
    add("can-fail-over", "Paired")
    add("one-rung-only", "Lonely")
    add("sleeping", "Lonely", enabled=False)
    problems, routines, read = postdeploy_probe.fleet_chain_problems(server)
    assert (routines, read) == (3, True)
    assert sorted(p.partition(":")[0] for p in problems) == ["one-rung-only", "sleeping"]
    assert all("no reachable fallback" in p for p in problems)


def test_an_empty_catalog_says_nothing_was_checked(tmp_path):
    """No catalog, no reading: the caller is told so, not handed an empty list that reads as a
    pass."""
    server = server_config(models={}, routines_home=tmp_path / "routines")

    assert postdeploy_probe.fleet_chain_problems(server) == ([], 0, False)


def test_an_unparseable_routine_is_left_to_validate(fleet):
    server, add = fleet
    add("fine", "Paired")
    add("broken", "Paired").write_text(": not yaml :\n  - [", encoding="utf-8")
    assert postdeploy_probe.fleet_chain_problems(server) == ([], 1, True)
