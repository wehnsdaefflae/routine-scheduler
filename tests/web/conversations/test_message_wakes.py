"""A message or an answer reaching a conversation: which reply it wakes, when it is refused
instead of stranded, and when that reply is the operator's admin leg."""

from __future__ import annotations

import shutil

import pytest

from decision_builders import quiet_runner_client
from rsched.core.paths import atomic_write_json
from servers import seeded_server


@pytest.fixture
def server(tmp_path):
    """Tmp homes over a copy of the real library seed."""
    return seeded_server(tmp_path)


@pytest.fixture
def client(server):
    with quiet_runner_client(server) as c:
        yield c, server


def test_message_racing_a_finish_still_wakes_the_run(client, monkeypatch):
    """The handler reads liveness before it writes the message. A run that ends in between would
    drain nothing, so liveness is read again after the write."""
    import rsched.web.conversations.messages as conv_messages

    c, server = client
    slug = c.post("/api/conversations", data={"text": "long job"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    run_id = c.get(f"/api/conversations/{slug}").json()["run_id"]
    ts = run_id.split(":")[1]        # fake_fire left it "running"

    real_save = conv_messages.save_attachments

    async def finish_mid_window(conv_dir_, files):
        # the run finishes AFTER the handler's liveness snapshot, BEFORE the re-check
        atomic_write_json(conv_dir / "runs" / ts / "status.json",
                          {"run_id": run_id, "state": "finished", "turn": 5})
        return await real_save(conv_dir_, files)

    monkeypatch.setattr(conv_messages, "save_attachments", finish_mid_window)
    c.app.state.runner.calls.clear()
    r = c.post(f"/api/conversations/{slug}/message", data={"text": "one more thing"})
    assert r.status_code == 200, r.text
    assert r.json()["delivery"] == "resumed"                  # not a stranded "mid-run"
    assert ("resume", slug) in c.app.state.runner.calls
    assert list((conv_dir / "inbox").glob("msg-*.json"))      # durable for the woken run


def test_message_to_terminal_conversation_refused_while_draining(client):
    """No resume starts while the daemon drains and nothing re-reads the inbox after the restart,
    so a message filed then would be stranded: both message routes refuse with a 503 and file
    nothing."""
    c, server = client
    slug = c.post("/api/conversations", data={"text": "Plan the week"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    ts = c.get(f"/api/conversations/{slug}").json()["run_id"].split(":")[1]
    # the run is finished (terminal), and the daemon has entered drain for a self-update restart
    atomic_write_json(conv_dir / "runs" / ts / "status.json",
                      {"run_id": f"{slug}:{ts}", "state": "finished", "turn": 3})
    c.app.state.runner.draining = True
    c.app.state.runner.calls.clear()
    before = len(list((conv_dir / "inbox").glob("msg-*.json")))

    r = c.post(f"/api/conversations/{slug}/message", data={"text": "also add the gym"})
    assert r.status_code == 503, r.text
    assert "NOT saved" in r.json()["detail"]

    r = c.post(f"/api/runs/{slug}:{ts}/converse", data={"text": "also add the gym"})
    assert r.status_code == 503, r.text
    assert "NOT saved" in r.json()["detail"]

    # nothing filed, nothing woken — the message was refused, not stranded
    assert len(list((conv_dir / "inbox").glob("msg-*.json"))) == before
    assert c.app.state.runner.calls == []

    # once the restart is done and drain clears, the SAME message lands and resumes normally
    c.app.state.runner.draining = False
    r = c.post(f"/api/conversations/{slug}/message", data={"text": "also add the gym"})
    assert r.status_code == 200 and r.json()["delivery"] == "resumed"
    assert len(list((conv_dir / "inbox").glob("msg-*.json"))) == before + 1


def test_create_refused_while_draining_leaves_no_conversation(client):
    """A conversation whose first reply was refused would sit in the list and be made again by
    the retry. A fire refused in a race with the gate takes its dir with it."""
    c, server = client
    c.app.state.runner.draining = True
    r = c.post("/api/conversations", data={"text": "Plan the week"})
    assert r.status_code == 503, r.text
    assert "NOT created" in r.json()["detail"]
    assert not list(server.conversations_home.glob("*/routine.yaml"))

    async def refused(cfg, *, reason="x"):
        return None

    c.app.state.runner.draining = False
    c.app.state.runner.fire = refused          # the gate closed between the check and the fire
    r = c.post("/api/conversations", data={"text": "Plan the week"})
    assert r.status_code == 503, r.text
    assert not list(server.conversations_home.glob("*/routine.yaml"))


def test_message_admin_token_drops_marker_only_when_valid(client, monkeypatch):
    """The marker lifts the capability gates of the resumed reply, once, so a wrong or absent
    token leaves none."""
    from rsched.permissions.admin import ADMIN_MARKER, ADMIN_TOKEN_ENV
    monkeypatch.setenv(ADMIN_TOKEN_ENV, "s3cret-admin-token")
    c, server = client
    slug = c.post("/api/conversations", data={"text": "Plan the week"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    ts = c.get(f"/api/conversations/{slug}").json()["run_id"].split(":")[1]
    run_dir = conv_dir / "runs" / ts
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"{slug}:{ts}", "state": "finished", "turn": 3})

    # no admin header → resume, but NO admin marker
    r = c.post(f"/api/conversations/{slug}/message", data={"text": "continue"})
    assert r.status_code == 200 and r.json()["delivery"] == "resumed"
    assert not (run_dir / ADMIN_MARKER).exists()

    # a WRONG token → resume, still NO marker (fail-closed)
    r = c.post(f"/api/conversations/{slug}/message", data={"text": "again"},
               headers={"x-admin-token": "wrong"})
    assert r.status_code == 200
    assert not (run_dir / ADMIN_MARKER).exists()

    # a VALID token → the one-shot admin marker is dropped on the resumed run dir
    r = c.post(f"/api/conversations/{slug}/message", data={"text": "now with admin"},
               headers={"x-admin-token": "s3cret-admin-token"})
    assert r.status_code == 200 and r.json()["delivery"] == "resumed"
    assert (run_dir / ADMIN_MARKER).exists()


def test_a_wake_that_raises_takes_the_admin_marker_back(client, monkeypatch):
    """A marker the failed wake left would hand the next, tokenless reply the full toolset."""
    from rsched.permissions.admin import ADMIN_HEADER, ADMIN_MARKER, ADMIN_TOKEN_ENV
    monkeypatch.setenv(ADMIN_TOKEN_ENV, "s3cret-admin-token")
    c, server = client
    slug = c.post("/api/conversations", data={"text": "Plan the week"}).json()["slug"]
    ts = c.get(f"/api/conversations/{slug}").json()["run_id"].split(":")[1]
    run_dir = server.conversations_home / slug / "runs" / ts
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"{slug}:{ts}", "state": "finished", "turn": 3})

    async def raises(cfg, ts=None, *, reason=""):
        assert (run_dir / ADMIN_MARKER).exists()
        raise OSError("no space left on device")

    monkeypatch.setattr(c.app.state.runner, "resume_terminal", raises)
    with pytest.raises(OSError, match="no space"):
        c.post(f"/api/conversations/{slug}/message", data={"text": "go on"},
               headers={ADMIN_HEADER: "s3cret-admin-token"})
    assert not (run_dir / ADMIN_MARKER).exists()


@pytest.mark.parametrize(("token", "admin"), [("s3cret-admin-token", True), ("wrong", False)])
def test_a_message_that_starts_the_first_run_carries_the_admin_choice(client, monkeypatch, token,
                                                                      admin):
    """A conversation can have no run yet. The message that starts its first one is an admin leg
    exactly when its token is valid, as one that resumes a run is."""
    from rsched.permissions.admin import ADMIN_HEADER, ADMIN_MARKER, ADMIN_TOKEN_ENV
    monkeypatch.setenv(ADMIN_TOKEN_ENV, "s3cret-admin-token")
    c, server = client
    slug = c.post("/api/conversations", data={"text": "Plan the week"}).json()["slug"]
    first = c.get(f"/api/conversations/{slug}").json()["run_id"].split(":")[1]
    runs = server.conversations_home / slug / "runs"
    shutil.rmtree(runs / first)

    r = c.post(f"/api/conversations/{slug}/message", data={"text": "go on"},
               headers={ADMIN_HEADER: token})
    assert r.status_code == 200, r.text
    assert (runs / r.json()["run_id"].split(":")[1] / ADMIN_MARKER).exists() is admin


def test_create_conversation_admin_token_drops_marker_only_when_valid(client, monkeypatch):
    """The first reply fires on create, so its marker has to be on the run dir before the engine
    boots."""
    from rsched.permissions.admin import ADMIN_MARKER, ADMIN_TOKEN_ENV
    monkeypatch.setenv(ADMIN_TOKEN_ENV, "s3cret-admin-token")
    c, server = client

    def _run_dir(resp):
        slug = resp["slug"]
        ts = resp["run_id"].split(":", 1)[1]
        return server.conversations_home / slug / "runs" / ts

    # no admin header → created + fired, but NO admin marker
    resp = c.post("/api/conversations", data={"text": "plan a trip"}).json()
    assert not (_run_dir(resp) / ADMIN_MARKER).exists()

    # a WRONG token → created, still NO marker (fail-closed)
    resp = c.post("/api/conversations", data={"text": "again"},
                  headers={"x-admin-token": "wrong"}).json()
    assert not (_run_dir(resp) / ADMIN_MARKER).exists()

    # a VALID token → the one-shot admin marker is planted on the first run dir
    resp = c.post("/api/conversations", data={"text": "now with admin"},
                  headers={"x-admin-token": "s3cret-admin-token"}).json()
    assert (_run_dir(resp) / ADMIN_MARKER).exists()


def test_answering_a_finished_conversation_resumes_it(client):
    """A conversation has no scheduled next run to read the answer, so the answer itself wakes
    it."""
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    ts = "20260712-120000"
    # the single run has finished (terminal) and left a deferred pending decision
    atomic_write_json(conv_dir / "runs" / ts / "status.json",
                      {"run_id": f"{slug}:{ts}", "state": "finished", "turn": 3})
    qid = "q-decide"
    atomic_write_json(conv_dir / "questions" / "pending" / f"{qid}.json",
                      {"qid": qid, "question": "Which way?", "mode": "deferred", "asked": ts})
    qs = c.get("/api/questions").json()["items"]
    assert any(q["qid"] == qid and q.get("conversation") for q in qs)
    r = c.post(f"/api/questions/{qid}/answer", json={"text": "left"})
    assert r.status_code == 200, r.text
    assert r.json().get("resumed") is True
    assert ("resume", slug) in c.app.state.runner.calls        # the finished run was woken
    assert (conv_dir / "inbox" / f"answer-{qid}.json").exists()


def test_conversation_questions_reach_decisions(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    atomic_write_json(conv_dir / "questions" / "pending" / "q-1.json",
                      {"qid": "q-1", "question": "Which branch?", "options": [],
                       "asked": "20260712-120000", "mode": "deferred", "type": "question"})
    qs = c.get("/api/questions").json()["items"]
    match = next(q for q in qs if q["qid"] == "q-1")
    assert match["conversation"] is True and match["routine"] == slug
    r = c.post("/api/questions/q-1/answer", json={"text": "main"})
    assert r.status_code == 200
    assert (conv_dir / "inbox" / "answer-q-1.json").exists()


def test_commands_catalog_and_command_flagged_message(client):
    """The composer offers the commands this conversation's capabilities allow, and a message
    sent as one carries the flag the engine executes on."""
    c, server = client
    slug = c.post("/api/conversations", data={"text": "hi there"}).json()["slug"]

    catalog = c.get(f"/api/conversations/{slug}/commands").json()
    kinds = {k["kind"] for k in catalog["kinds"]}
    assert {"util", "read_file", "write_file", "edit_file"} <= kinds
    assert all(k["usage"].startswith("/") for k in catalog["kinds"])
    # conversations hold the memory permission by default → memory commands offered
    assert "memory_read" in kinds

    r = c.post(f"/api/conversations/{slug}/message",
               data={"text": "/read_file instruction.md", "command": "1"})
    assert r.status_code == 200
    from rsched.core.paths import read_json as _rj
    msgs = sorted((server.conversations_home / slug / "inbox").glob("msg-*.json"))
    flagged = [m for m in msgs if (_rj(m) or {}).get("command")]
    assert len(flagged) == 1
    assert _rj(flagged[0])["text"] == "/read_file instruction.md"
