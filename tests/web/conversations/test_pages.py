"""What a conversation's page reads and deletes: its artifacts, its phase, and the conversation
itself."""

from __future__ import annotations

import asyncio
import shutil

import pytest

from decision_builders import quiet_runner_client
from rsched.core.paths import atomic_write_json
from rsched.runs import conversations as conv_mod
from servers import seeded_server


@pytest.fixture
def server(tmp_path):
    """Tmp homes over a copy of the real library seed."""
    return seeded_server(tmp_path)


@pytest.fixture
def client(server):
    with quiet_runner_client(server) as c:
        yield c, server


def test_artifacts_list_and_serving(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "make a report"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    (conv_dir / "artifacts" / "report.md").write_text("# hi")
    (conv_dir / "artifacts" / "sub").mkdir()
    (conv_dir / "artifacts" / "sub" / "chart.html").write_text("<b>x</b>")
    arts = c.get(f"/api/conversations/{slug}/artifacts").json()
    assert {a["path"] for a in arts} == {"artifacts/report.md", "artifacts/sub/chart.html"}
    r = c.get(f"/api/conversations/{slug}/file", params={"path": "artifacts/report.md"})
    assert r.status_code == 200 and r.text == "# hi"
    assert "markdown" in r.headers["content-type"]
    # only artifacts/ and attachments/ are servable — never the recipe or state
    assert c.get(f"/api/conversations/{slug}/file",
                 params={"path": "routine.yaml"}).status_code == 400
    assert c.get(f"/api/conversations/{slug}/file",
                 params={"path": "artifacts/../routine.yaml"}).status_code in (400, 404)


def test_artifact_delete_scoped_to_artifacts_dir(client):
    """An attachment is the user's upload, so no artifact delete reaches it."""
    c, server = client
    slug = c.post("/api/conversations", data={"text": "make a report"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    (conv_dir / "artifacts" / "report.md").write_text("# hi")
    (conv_dir / "attachments" / "input.pdf").write_bytes(b"%PDF")
    r = c.delete(f"/api/conversations/{slug}/artifacts",
                 params={"path": "artifacts/report.md"})
    assert r.status_code == 200 and r.json()["deleted"] == "artifacts/report.md"
    assert not (conv_dir / "artifacts" / "report.md").exists()
    assert c.delete(f"/api/conversations/{slug}/artifacts",
                    params={"path": "attachments/input.pdf"}).status_code == 400
    assert (conv_dir / "attachments" / "input.pdf").exists()


def test_conversation_phase_mapping():
    for s in ("running", "queued", "starting"):
        assert conv_mod.conversation_phase(s) == "working"
    for s in ("finished", "failed", "aborted", "waiting_user", "new", None):
        assert conv_mod.conversation_phase(s) == "waiting for you"


def test_conversation_phasegraph_reflects_run_state(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "do a thing"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    ts = "20260712-120000"
    # fake_fire wrote status.json state=running → the diagram lights "working"
    g = c.get(f"/api/conversations/{slug}/phasegraph").json()
    assert [s["name"] for s in g["phases"]] == ["working", "waiting for you"]
    assert g["current"] == "working"
    # a finished reply → it is the user's turn again ("waiting for you")
    atomic_write_json(conv_dir / "runs" / ts / "status.json",
                      {"run_id": f"{slug}:{ts}", "state": "finished", "turn": 2})
    assert c.get(f"/api/conversations/{slug}/phasegraph").json()["current"] == "waiting for you"


def test_delete_guarded_while_active(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    # the fake fire leaves the run 'running' → the conversation counts as active
    assert c.delete(f"/api/conversations/{slug}").status_code == 409
    assert (server.conversations_home / slug).exists()


def test_delete_conversation_removes_the_tree_off_the_event_loop(client, monkeypatch):
    """A long conversation is thousands of files: removed on the event loop, it would freeze
    every stream meanwhile."""

    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    ts = "20260712-120000"
    atomic_write_json(conv_dir / "runs" / ts / "status.json",
                      {"run_id": f"{slug}:{ts}", "state": "finished", "turn": 1})
    real, on_loop = shutil.rmtree, []

    def spy(path, *args, **kwargs):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", spy)
    assert c.delete(f"/api/conversations/{slug}").status_code == 200
    assert not conv_dir.exists() and on_loop == [False]
