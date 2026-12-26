"""Who may call each route outside the routine, conversation, question, pending and settings
packages, which hold their own table in `routines/test_route_authority.py`. `ROUTES` is the table:
every route these packages define has a row in it, under the credential it takes. A new route fails
here until somebody decides its row.
"""

from __future__ import annotations

import importlib
import math
import pkgutil

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import rsched.web
from rsched.web.app import create_app
from servers import TEST_TOKEN, make_test_server

ROUTINE_TOKEN = "routine-tok"

#: What a run's token may read, what only the operator may read, what only the operator may do,
#: what anybody may load, and the sockets, which take a ticket or a pass instead of a bearer.
READ, SEALED_READ, WRITE, OPEN, SOCKET = "read", "sealed read", "write", "open", "socket"

#: The packages whose table is the other one.
ELSEWHERE = {"routines", "conversations", "questions", "pending", "settings"}

ROUTES: dict[str, dict[str, str]] = {
    "connections": {
        SEALED_READ: """
            GET /api/settings/oauth
            GET /api/settings/oauth/flow/{flow_id}""",
        WRITE: """
            PUT /api/settings/oauth/public-url
            PUT /api/settings/oauth/{provider}/scopes
            DELETE /api/settings/oauth/{provider}/{account}
            POST /api/settings/oauth/{provider}/authorize-start""",
        OPEN: "GET /oauth/callback",
    },
    "control": {
        WRITE: """
            POST /api/settings/pause
            DELETE /api/settings/pause
            POST /api/settings/restart
            DELETE /api/settings/restart""",
    },
    "diagnostics": {WRITE: "POST /api/ui-trace"},
    "files": {},
    "fleet": {
        READ: """
            GET /api/changes
            GET /api/changes/{slug}
            GET /api/changes/{slug}/outcome
            GET /api/changes/{slug}/cost
            GET /api/changes/{slug}/summary
            GET /api/health/blocked
            GET /api/health/events
            GET /api/health/wrong-turns
            GET /api/health/cost-regressions
            GET /api/items
            GET /api/items/orphans
            GET /api/lanes
            GET /api/stats
            GET /api/routines-token-pace""",
        SEALED_READ: """
            GET /api/hook-activity
            GET /api/judge-evals
            GET /api/search""",
        WRITE: """
            POST /api/audit/feedback
            PUT /api/audit/feedback/{msg_id}
            POST /api/items/orphans/{report_id}/discard
            POST /api/items/{item_id}/read
            POST /api/items/read-all
            POST /api/judge-evals/label
            PUT /api/lanes/default
            POST /api/lanes
            PATCH /api/lanes/{lane_id}
            DELETE /api/lanes/{lane_id}
            POST /api/lanes/{lane_id}/run""",
    },
    "library": {
        READ: """
            GET /api/library
            GET /api/library/{kind}/{slug}
            GET /api/playbooks
            GET /api/playbooks/{slug}
            GET /api/playbooks/{slug}/detail/{name}
            GET /api/workflows/{slug}""",
        WRITE: """
            PUT /api/library/{kind}/{slug}
            DELETE /api/library/{kind}/{slug}
            POST /api/library/{kind}/{slug}/impact
            PUT /api/playbooks/{slug}
            DELETE /api/playbooks/{slug}
            PUT /api/workflows/{slug}
            DELETE /api/workflows/{slug}""",
    },
    "live": {},
    "runs": {
        READ: """
            GET /api/runs
            GET /api/runs/{run_id}
            GET /api/runs/{run_id}/transcript
            GET /api/runs/{run_id}/phases
            GET /api/runs/{run_id}/prompt-segment
            GET /api/runs/{run_id}/tree
            GET /api/runs/{run_id}/plan
            GET /api/runs/{run_id}/claims
            GET /api/runs/{run_id}/files
            GET /api/runs/{run_id}/file
            GET /api/runs/{run_id}/undo""",
        WRITE: """
            POST /api/runs/{run_id}/pause
            POST /api/runs/{run_id}/resume
            POST /api/runs/{run_id}/model
            POST /api/runs/{run_id}/deliberation
            POST /api/runs/{run_id}/supervise
            POST /api/runs/{run_id}/cancel-action
            POST /api/runs/{run_id}/abort
            POST /api/runs/{run_id}/resume-run
            POST /api/runs/{run_id}/rewind
            POST /api/runs/{run_id}/undo
            POST /api/runs/{run_id}/inject
            POST /api/runs/{run_id}/converse""",
        SOCKET: "WS /api/runs/{run_id}/events",
    },
    "screens": {
        SEALED_READ: """
            GET /browser-view/{path:path}
            GET /desktop-view/{path:path}""",
        WRITE: """
            POST /api/browser-view/pass
            POST /api/desktop-view/pass""",
        SOCKET: """
            WS /browser-view/websockify
            WS /desktop-view/websockify""",
    },
    "system": {
        READ: """
            GET /api/status
            GET /api/credential-names
            GET /api/credential-screen
            GET /api/llm-tasks
            GET /api/push""",
        SEALED_READ: """
            GET /api/debug/threads
            GET /api/debug/slow
            GET /api/desktops
            GET /api/fs/list""",
        WRITE: """
            POST /api/desktops/{name}/stop
            POST /api/stream-ticket
            POST /api/push/subscribe
            POST /api/push/unsubscribe
            POST /api/push/present
            POST /api/push/test
            POST /api/setup/complete""",
        OPEN: """
            GET /
            GET /sw.js
            GET /manifest.webmanifest""",
        SOCKET: "WS /api/events",
    },
}


def rows(*kinds: str, package: str = "") -> list[tuple[str, str]]:
    """The (method, path) rows of these kinds, of one package or of all."""
    return [(method, path) for name, table in ROUTES.items() if package in ("", name)
            for kind in kinds for method, path in
            (line.split() for line in table.get(kind, "").splitlines() if line.strip())]


def defined(package: str) -> set[tuple[str, str]]:
    """Every (method, path) a module of `package` defines, mounted or not, without its prefix."""
    root = importlib.import_module(f"rsched.web.{package}")
    names = [f"{root.__name__}.{m.name}" for m in pkgutil.iter_modules(root.__path__)]
    return {(method, route.path)
            for name in names
            for router in vars(importlib.import_module(name)).values()
            if isinstance(router, APIRouter)
            for route in router.routes
            if getattr(getattr(route, "endpoint", None), "__module__", "") == name
            for method in getattr(route, "methods", ["WS"])}


@pytest.fixture
def app(tmp_path):
    """An app with no screen configured, so that no row reaches a machine beyond this process."""
    built = create_app(make_test_server(tmp_path, routine_token=ROUTINE_TOKEN),
                       with_scheduler=False)
    built.state.slow_request_s = math.inf        # a stall snapshot is a file no caller wrote
    return built


def ask(client, *kinds: str, token: str = "") -> dict:
    """{row: response} of every row of these kinds, each `{param}` filled with `ghost`, a name
    nothing has. A body is sent only where the method takes one, and it is empty."""
    out = {}
    for method, path in rows(*kinds):
        url = "/".join("ghost" if part.startswith("{") else part for part in path.split("/"))
        out[f"{method} {path}"] = client.request(
            method, url, json=None if method in ("GET", "DELETE") else {},
            headers={"Authorization": f"Bearer {token}"} if token else {})
    return out


def test_every_package_of_the_web_layer_has_a_table():
    packages = {m.name for m in pkgutil.iter_modules(rsched.web.__path__) if m.ispkg}
    assert set(ROUTES) == packages - ELSEWHERE


@pytest.mark.parametrize("package", ROUTES)
def test_every_route_has_a_row(package):
    """A new route is a decision about who may call it: it is red here until its row says so."""
    table = rows(READ, SEALED_READ, WRITE, OPEN, SOCKET, package=package)
    assert len(table) == len(set(table))
    assert {(method, path.removeprefix("/api")) for method, path in table} == defined(package)


def test_every_row_is_mounted(app):
    """A row whose router the app forgot would answer 404 to everybody and pass as admitted."""
    def walk(routes):
        for route in routes:
            inner = getattr(route, "original_router", None)
            if isinstance(route, APIRoute):
                yield from ((method, route.path) for method in route.methods)
            elif inner is not None:
                yield from walk(inner.routes)
    documented = {(method.upper(), path) for path, item in app.openapi()["paths"].items()
                  for method in item}
    served = documented | set(walk(app.routes))
    assert set(rows(READ, SEALED_READ, WRITE, OPEN)) - served == set()


def test_each_credential_reaches_exactly_its_rows(app, tmp_path):
    """A run carries the routine token, so a write it could make would let it lift its own denial,
    and a sealed read would tell it what its jail withholds. The console drops its stored token on
    `insufficient_scope`, and on no other 403."""
    def files() -> dict:
        # the search index is the daemon's own, rebuilt behind any request
        return {str(p): p.read_bytes()
                for p in [tmp_path / "config.yaml", *(tmp_path / "routines").rglob("*")]
                if p.is_file() and not p.name.startswith("search.sqlite3")}

    with TestClient(app, raise_server_exceptions=False) as client:
        before = files()
        bare = ask(client, READ, SEALED_READ, WRITE)
        assert {row: r.status_code for row, r in bare.items() if r.status_code != 401} == {}
        sealed = ask(client, SEALED_READ, WRITE, token=ROUTINE_TOKEN)
        assert {row: r.status_code for row, r in sealed.items() if r.status_code != 403} == {}
        assert {row for row, r in sealed.items() if 'error="insufficient_scope"'
                not in r.headers.get("www-authenticate", "")} == set()
        assert files() == before
        readable = ask(client, READ, token=ROUTINE_TOKEN)
        operator = ask(client, READ, SEALED_READ, WRITE, token=TEST_TOKEN)
        anybody = ask(client, OPEN)
    for answers in (readable, operator, anybody):
        assert {row: r.status_code for row, r in answers.items()
                if r.status_code in (401, 403)} == {}
    assert {row: r.status_code for row, r in anybody.items()
            if r.status_code != 200 and row != "GET /oauth/callback"} == {}
