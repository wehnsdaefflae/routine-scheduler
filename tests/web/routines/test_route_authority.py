"""Who may call each route of the routine, conversation, question, pending and settings packages.
`ROUTES` holds a row for each, under the credential it takes, so a new route is red here until
somebody decides its row.
"""

from __future__ import annotations

import importlib
import pkgutil

import pytest
import yaml
from fastapi import APIRouter
from fastapi.testclient import TestClient

from rsched.secrets import store as secrets
from rsched.web.app import create_app
from servers import TEST_TOKEN, make_test_server

ROUTINE_TOKEN = "routine-tok"

#: What a run's token may read, what only the operator may read, what only the operator may do,
#: and what a third party calls with no bearer at all.
READ, SEALED_READ, WRITE, OPEN = "read", "sealed read", "write", "open"

ROUTES: dict[str, dict[str, str]] = {
    "routines": {
        READ: """
            GET /routines
            GET /routines/{slug}
            GET /routines/{slug}/surface
            GET /routines/{slug}/health
            GET /routines/{slug}/phasegraph
            GET /routines/{slug}/recipe
            GET /routines/{slug}/jobs
            GET /routines/{slug}/artifacts
            GET /routines/{slug}/artifact
            GET /routines/{slug}/attachment
            GET /routines/{slug}/file
            GET /routines/{slug}/scripts
            GET /routines/{slug}/settings
            GET /routines/{slug}/schedule-once
            GET /routines/{slug}/finish-line
            GET /routines/{slug}/messages
            GET /patterns
            GET /patterns/{slug}
            GET /gate/kinds
            GET /schedule/week""",
        SEALED_READ: """
            GET /routines/{slug}/secrets
            GET /conversations/{slug}/secrets""",
        WRITE: """
            PATCH /routines/{slug}
            POST /routines/{slug}/run
            POST /routines/{slug}/archive
            POST /routines/{slug}/recipe/revert
            PATCH /routines/{slug}/jobs/{tid}
            DELETE /routines/{slug}/reminders/{rid}
            DELETE /routines/{slug}/artifacts
            PUT /routines/{slug}/file
            PUT /routines/{slug}/secrets
            DELETE /routines/{slug}/secrets/{key}
            PUT /conversations/{slug}/secrets
            DELETE /conversations/{slug}/secrets/{key}
            POST /routines/{slug}/settings
            DELETE /routines/{slug}/settings/draft
            POST /routines/{slug}/settings/follow
            POST /routines/{slug}/settings/recommend
            POST /routines/{slug}/patterns
            DELETE /patterns/{slug}
            POST /routines/{slug}/gate/test
            POST /routines/{slug}/schedule-once
            DELETE /routines/{slug}/schedule-once/{req_id}
            PUT /routines/{slug}/finish-line
            POST /routines/{slug}/messages
            POST /routines/{slug}/bug-reports
            PUT /routines/{slug}/messages/{msg_id}
            DELETE /routines/{slug}/messages/{msg_id}
            DELETE /routines/{slug}/outbox/{report_id}""",
        OPEN: "POST /webhooks/{slug}/{token}",
    },
    "conversations": {
        READ: """
            GET /conversations
            GET /conversations/defaults
            GET /conversations/{slug}
            GET /conversations/{slug}/phasegraph
            GET /conversations/{slug}/scripts
            GET /conversations/{slug}/artifacts
            GET /conversations/{slug}/file
            GET /conversations/{slug}/commands
            GET /conversations/{slug}/messages
            GET /conversations/{slug}/declined
            GET /conversations/{slug}/grants
            GET /conversations/{slug}/secret-exposure
            GET /conversations/{slug}/background
            GET /conversations/{slug}/lineage
            GET /runs/{run_id}/flag-refusal""",
        WRITE: """
            POST /conversations
            PATCH /conversations/{slug}
            DELETE /conversations/{slug}
            DELETE /conversations/{slug}/artifacts
            POST /conversations/{slug}/message
            PUT /conversations/{slug}/messages/{msg_id}
            DELETE /conversations/{slug}/messages/{msg_id}
            POST /conversations/{slug}/rules
            PUT /conversations/{slug}/permissions
            POST /conversations/{slug}/playbook
            PUT /conversations/{slug}/playbook
            POST /conversations/{slug}/declined/clear
            POST /conversations/{slug}/grants/clear
            PUT /conversations/{slug}/secret-exposure
            POST /conversations/{slug}/background
            POST /conversations/{slug}/background/{taskid}/cancel
            POST /conversations/{slug}/branch
            POST /conversations/{slug}/handback
            POST /runs/{run_id}/flag-refusal""",
    },
    "questions": {
        READ: """
            GET /questions
            GET /questions/{qid}/a2ui""",
        WRITE: """
            POST /questions/{qid}/snooze
            POST /questions/{qid}/answer
            POST /questions/{qid}/decline
            POST /questions/{qid}/revise
            POST /questions/{qid}/defer
            POST /questions/{qid}/deliver
            POST /questions/{qid}/settle
            POST /questions/{qid}/patch-applied
            POST /questions/{qid}/patch-dismissed
            POST /questions/{qid}/retract
            POST /questions/{qid}/supersede""",
    },
    "pending": {
        READ: "GET /pending-creations",
        WRITE: """
            POST /pending-creations/{pid}/revise
            POST /pending-creations/{pid}/materialize
            POST /pending-creations/{pid}/discard""",
    },
    "settings": {
        SEALED_READ: """
            GET /settings/endpoints
            GET /settings/endpoints/{name}/credits
            GET /settings/endpoints/{name}/model-ids
            GET /settings/models
            GET /settings/decisions
            GET /settings/machines
            GET /settings/machines/{name}/install-command
            GET /settings/secrets
            GET /settings/server
            GET /settings/source""",
        WRITE: """
            POST /settings/endpoints
            PUT /settings/endpoints/{name}
            DELETE /settings/endpoints/{name}
            POST /settings/endpoints/{name}/test
            POST /settings/models
            PUT /settings/models/{name}
            DELETE /settings/models/{name}
            PATCH /settings/models/{name}/row
            PUT /settings/system-model
            PUT /settings/tool-call-model
            PUT /settings/compaction-model
            PUT /settings/uncensored-model
            POST /settings/decision-endpoints
            PUT /settings/decision-endpoints/{name}
            DELETE /settings/decision-endpoints/{name}
            POST /settings/decision-models
            PUT /settings/decision-models/{name}
            DELETE /settings/decision-models/{name}
            POST /settings/decision-models/{name}/test
            PUT /settings/decision-defaults
            PUT /settings/machines/{name}
            DELETE /settings/machines/{name}
            POST /settings/machines/scan
            POST /settings/machines/{name}/test
            POST /settings/machines/{name}/key
            POST /settings/machines/{name}/install
            PUT /settings/secrets
            DELETE /settings/secrets/{key}
            PUT /settings/secrets/{key}/entry
            DELETE /settings/secrets/{key}/entry/{name}
            PUT /settings/server
            PATCH /settings/server
            PUT /settings/source
            POST /settings/test-remote""",
    },
}


def rows(*kinds: str) -> list[tuple[str, str]]:
    """The (method, path) rows of these kinds, across the packages."""
    return [(method, path) for table in ROUTES.values() for kind in kinds
            for method, path in (line.split() for line in table.get(kind, "").splitlines()
                                 if line.strip())]


def defined(package: str) -> set[tuple[str, str]]:
    """Every (method, path) a module of `package` defines, mounted or not."""
    root = importlib.import_module(f"rsched.web.{package}")
    names = [f"{root.__name__}.{m.name}" for m in pkgutil.iter_modules(root.__path__)]
    return {(method, route.path)
            for name in names
            for router in vars(importlib.import_module(name)).values()
            if isinstance(router, APIRouter)
            for route in router.routes
            if getattr(getattr(route, "endpoint", None), "__module__", "") == name
            for method in route.methods}


@pytest.fixture
def app(tmp_path, monkeypatch):
    """The app over tmp homes holding a routine and a conversation, both called `held`."""
    monkeypatch.setattr(secrets, "secrets_path", lambda: tmp_path / "store" / "secrets.env")
    server = make_test_server(tmp_path, routine_token=ROUTINE_TOKEN,
                              conversations_home=str(tmp_path / "conversations"))
    for home in (server.routines_home, server.conversations_home):
        (home / "held").mkdir(parents=True)
        (home / "held" / "routine.yaml").write_text(
            yaml.safe_dump({"slug": "held", "name": "held"}), encoding="utf-8")
        (home / "held" / "main.md").write_text("# held\n", encoding="utf-8")
    return create_app(server, with_scheduler=False)


def ask(client, *kinds: str, token: str = "", name: str = "held") -> dict:
    """{row: response} of every row of these kinds, each `{param}` filled with `name`. A body is
    sent only where the method takes one, and it is empty: authority is settled before it is read.
    """
    out = {}
    for method, path in rows(*kinds):
        url = "/api" + "/".join(name if part.startswith("{") else part
                                for part in path.split("/"))
        out[f"{method} {path}"] = client.request(
            method, url, json=None if method in ("GET", "DELETE") else {},
            headers={"Authorization": f"Bearer {token}"} if token else {})
    return out


@pytest.mark.parametrize("package", ROUTES)
def test_every_route_has_a_row(package):
    """A new route is a decision about who may call it: it is red here until its row says so."""
    table = [tuple(line.split()) for block in ROUTES[package].values()
             for line in block.splitlines() if line.strip()]
    assert len(table) == len(set(table))
    assert set(table) == defined(package)


def test_every_row_is_mounted(app):
    """A row whose router the app forgot would answer 404 to everybody and pass as admitted."""
    served = {(method.upper(), path.removeprefix("/api"))
              for path, item in app.openapi()["paths"].items() for method in item}
    assert set(rows(READ, SEALED_READ, WRITE, OPEN)) - served == set()


def test_each_credential_reaches_exactly_its_rows(app, tmp_path):
    """A run carries the routine token, so a write it could make would let it lift its own denial
    or hand itself a secret, and a sealed read would tell it what its jail withholds. The console
    drops its stored token on `insufficient_scope`, and on no other 403."""
    def files() -> dict:
        homes = [tmp_path / home for home in ("routines", "conversations", "store")]
        kept = [tmp_path / "config.yaml", *(p for home in homes for p in home.rglob("*"))]
        # the search index is the daemon's own, rebuilt behind any request
        return {str(p): p.read_bytes() for p in kept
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
        # Nothing is called `ghost`, so what answers the operator is a handler's 404 or its
        # verdict on an empty body, never the tier.
        operator = ask(client, READ, SEALED_READ, WRITE, token=TEST_TOKEN, name="ghost")
        # A third party holds no bearer: the token in the URL is judged, whoever sends it.
        hooks = [r for token in ("", ROUTINE_TOKEN, TEST_TOKEN)
                 for r in ask(client, OPEN, token=token).values()]
    for answers in (readable, operator):
        assert {row: r.status_code for row, r in answers.items()
                if r.status_code in (401, 403)} == {}
    assert [r.status_code for r in hooks] == [404, 404, 404]
