"""Who may call each route of the routine, conversation, question, pending and settings packages.
`ROUTES` holds a row for each, under the credential it takes, so a new route is red here until
somebody decides its row.
"""

from __future__ import annotations

import pytest
import yaml
from fastapi.testclient import TestClient

from route_tables import ROUTINE_TOKEN, ask_routes, defined_routes, route_rows
from rsched.secrets import store as secrets
from rsched.web.app import create_app
from servers import TEST_TOKEN, make_test_server

#: What a run's token may read, what only the operator may read, what only the operator may do,
#: and what a third party calls with no bearer at all.
READ, SEALED_READ, WRITE, OPEN = "read", "sealed read", "write", "open"

ROUTES: dict[str, dict[str, str]] = {
    "routines": {
        READ: """
            GET /api/routines
            GET /api/routines/{slug}
            GET /api/routines/{slug}/surface
            GET /api/routines/{slug}/health
            GET /api/routines/{slug}/phasegraph
            GET /api/routines/{slug}/recipe
            GET /api/routines/{slug}/jobs
            GET /api/routines/{slug}/artifacts
            GET /api/routines/{slug}/artifact
            GET /api/routines/{slug}/attachment
            GET /api/routines/{slug}/file
            GET /api/routines/{slug}/scripts
            GET /api/routines/{slug}/settings
            GET /api/routines/{slug}/schedule-once
            GET /api/routines/{slug}/finish-line
            GET /api/routines/{slug}/messages
            GET /api/patterns
            GET /api/patterns/{slug}
            GET /api/gate/kinds
            GET /api/schedule/week""",
        SEALED_READ: """
            GET /api/routines/{slug}/secrets
            GET /api/conversations/{slug}/secrets""",
        WRITE: """
            PATCH /api/routines/{slug}
            POST /api/routines/{slug}/run
            POST /api/routines/{slug}/archive
            POST /api/routines/{slug}/recipe/revert
            PATCH /api/routines/{slug}/jobs/{tid}
            DELETE /api/routines/{slug}/reminders/{rid}
            DELETE /api/routines/{slug}/artifacts
            PUT /api/routines/{slug}/file
            PUT /api/routines/{slug}/secrets
            DELETE /api/routines/{slug}/secrets/{key}
            PUT /api/conversations/{slug}/secrets
            DELETE /api/conversations/{slug}/secrets/{key}
            POST /api/routines/{slug}/settings
            DELETE /api/routines/{slug}/settings/draft
            POST /api/routines/{slug}/settings/follow
            POST /api/routines/{slug}/settings/recommend
            POST /api/routines/{slug}/patterns
            DELETE /api/patterns/{slug}
            POST /api/routines/{slug}/gate/test
            POST /api/routines/{slug}/schedule-once
            DELETE /api/routines/{slug}/schedule-once/{req_id}
            PUT /api/routines/{slug}/finish-line
            POST /api/routines/{slug}/messages
            POST /api/routines/{slug}/bug-reports
            PUT /api/routines/{slug}/messages/{msg_id}
            DELETE /api/routines/{slug}/messages/{msg_id}
            DELETE /api/routines/{slug}/outbox/{report_id}""",
        OPEN: "POST /api/webhooks/{slug}/{token}",
    },
    "conversations": {
        READ: """
            GET /api/conversations
            GET /api/conversations/defaults
            GET /api/conversations/{slug}
            GET /api/conversations/{slug}/phasegraph
            GET /api/conversations/{slug}/scripts
            GET /api/conversations/{slug}/artifacts
            GET /api/conversations/{slug}/file
            GET /api/conversations/{slug}/commands
            GET /api/conversations/{slug}/messages
            GET /api/conversations/{slug}/declined
            GET /api/conversations/{slug}/grants
            GET /api/conversations/{slug}/secret-exposure
            GET /api/conversations/{slug}/background
            GET /api/conversations/{slug}/lineage
            GET /api/runs/{run_id}/flag-refusal""",
        WRITE: """
            POST /api/conversations
            PATCH /api/conversations/{slug}
            DELETE /api/conversations/{slug}
            DELETE /api/conversations/{slug}/artifacts
            POST /api/conversations/{slug}/message
            PUT /api/conversations/{slug}/messages/{msg_id}
            DELETE /api/conversations/{slug}/messages/{msg_id}
            POST /api/conversations/{slug}/rules
            PUT /api/conversations/{slug}/permissions
            POST /api/conversations/{slug}/playbook
            PUT /api/conversations/{slug}/playbook
            POST /api/conversations/{slug}/declined/clear
            POST /api/conversations/{slug}/grants/clear
            PUT /api/conversations/{slug}/secret-exposure
            POST /api/conversations/{slug}/background
            POST /api/conversations/{slug}/background/{taskid}/cancel
            POST /api/conversations/{slug}/branch
            POST /api/conversations/{slug}/handback
            POST /api/runs/{run_id}/flag-refusal""",
    },
    "questions": {
        READ: """
            GET /api/questions
            GET /api/questions/{qid}/a2ui""",
        WRITE: """
            POST /api/questions/{qid}/snooze
            POST /api/questions/{qid}/answer
            POST /api/questions/{qid}/attachments
            POST /api/questions/{qid}/decline
            POST /api/questions/{qid}/revise
            POST /api/questions/{qid}/defer
            POST /api/questions/{qid}/deliver
            POST /api/questions/{qid}/settle
            POST /api/questions/{qid}/patch-applied
            POST /api/questions/{qid}/patch-dismissed
            POST /api/questions/{qid}/retract
            POST /api/questions/{qid}/supersede""",
    },
    "pending": {
        READ: "GET /api/pending-creations",
        WRITE: """
            POST /api/pending-creations/{pid}/revise
            POST /api/pending-creations/{pid}/materialize
            POST /api/pending-creations/{pid}/discard""",
    },
    "settings": {
        SEALED_READ: """
            GET /api/settings/endpoints
            GET /api/settings/endpoints/{name}/credits
            GET /api/settings/endpoints/{name}/model-ids
            GET /api/settings/models
            GET /api/settings/decisions
            GET /api/settings/machine
            GET /api/settings/machine/network
            GET /api/settings/machines
            GET /api/settings/machines/{name}/install-command
            GET /api/settings/secrets
            GET /api/settings/server
            GET /api/settings/source""",
        WRITE: """
            POST /api/settings/endpoints
            PUT /api/settings/endpoints/{name}
            DELETE /api/settings/endpoints/{name}
            POST /api/settings/endpoints/{name}/test
            POST /api/settings/models
            PUT /api/settings/models/{name}
            DELETE /api/settings/models/{name}
            PATCH /api/settings/models/{name}/row
            PUT /api/settings/system-model
            PUT /api/settings/tool-call-model
            PUT /api/settings/compaction-model
            PUT /api/settings/uncensored-model
            POST /api/settings/decision-endpoints
            PUT /api/settings/decision-endpoints/{name}
            DELETE /api/settings/decision-endpoints/{name}
            POST /api/settings/decision-models
            PUT /api/settings/decision-models/{name}
            DELETE /api/settings/decision-models/{name}
            POST /api/settings/decision-models/{name}/test
            PUT /api/settings/decision-defaults
            PUT /api/settings/machine
            PUT /api/settings/machine/network
            POST /api/settings/machine/network/check
            PUT /api/settings/machines/{name}
            DELETE /api/settings/machines/{name}
            POST /api/settings/machines/scan
            POST /api/settings/machines/{name}/test
            POST /api/settings/machines/{name}/key
            POST /api/settings/machines/{name}/install
            PUT /api/settings/secrets
            DELETE /api/settings/secrets/{key}
            PUT /api/settings/secrets/{key}/entry
            DELETE /api/settings/secrets/{key}/entry/{name}
            PUT /api/settings/server
            PATCH /api/settings/server
            PUT /api/settings/source
            POST /api/settings/test-remote""",
    },
}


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


@pytest.mark.parametrize("package", ROUTES)
def test_every_route_has_a_row(package):
    """A new route is a decision about who may call it: it is red here until its row says so."""
    table = route_rows(ROUTES, READ, SEALED_READ, WRITE, OPEN, package=package)
    assert len(table) == len(set(table))
    assert {(method, path.removeprefix("/api"))
            for method, path in table} == defined_routes(package)


def test_every_row_is_mounted(app):
    """A row whose router the app forgot would answer 404 to everybody and pass as admitted."""
    served = {(method.upper(), path)
              for path, item in app.openapi()["paths"].items() for method in item}
    assert set(route_rows(ROUTES, READ, SEALED_READ, WRITE, OPEN)) - served == set()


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
        bare = ask_routes(client, route_rows(ROUTES, READ, SEALED_READ, WRITE), name="held")
        assert {row: r.status_code for row, r in bare.items() if r.status_code != 401} == {}
        sealed = ask_routes(client, route_rows(ROUTES, SEALED_READ, WRITE), token=ROUTINE_TOKEN,
                            name="held")
        assert {row: r.status_code for row, r in sealed.items() if r.status_code != 403} == {}
        assert {row for row, r in sealed.items() if 'error="insufficient_scope"'
                not in r.headers.get("www-authenticate", "")} == set()
        assert files() == before
        readable = ask_routes(client, route_rows(ROUTES, READ), token=ROUTINE_TOKEN, name="held")
        # Nothing is called `ghost`, so what answers the operator is a handler's 404 or its
        # verdict on an empty body, never the tier.
        operator = ask_routes(client, route_rows(ROUTES, READ, SEALED_READ, WRITE),
                              token=TEST_TOKEN)
        # A third party holds no bearer: the token in the URL is judged, whoever sends it.
        hooks = [r for token in ("", ROUTINE_TOKEN, TEST_TOKEN)
                 for r in ask_routes(client, route_rows(ROUTES, OPEN), token=token,
                                     name="held").values()]
    for answers in (readable, operator):
        assert {row: r.status_code for row, r in answers.items()
                if r.status_code in (401, 403)} == {}
    assert [r.status_code for r in hooks] == [404, 404, 404]
