"""Where a conversation's commands run: chosen before the first reply or changed later, and while the
virtual machine cannot be used, refused before anything is created or a message is filed."""

from __future__ import annotations

import pytest
import yaml

from decision_builders import quiet_runner_client
from rsched.config import load_routine
from rsched.runs import conversations as conv_mod
from servers import seeded_server


@pytest.fixture
def client(tmp_path):
    server = seeded_server(tmp_path)
    with quiet_runner_client(server) as c:
        yield c, server


def test_a_new_conversation_runs_in_the_jail_unless_told_otherwise(client):
    c, server = client
    for sent in ({}, {"isolation": "landlock"}):
        slug = c.post("/api/conversations", data={"text": "hello", **sent}).json()["slug"]
        assert c.get(f"/api/conversations/{slug}").json()["isolation"] == "landlock"
    cfg, problems = load_routine(conv_mod.create_conversation(
        server, slug="c-vm", first_message="hello", isolation="vm"))
    assert (cfg.isolation, problems) == ("vm", [])


@pytest.mark.parametrize(("chosen", "status", "said"), [
    ("vm", 409, "NOT created"), ("jail", 400, "landlock, vm")])
def test_a_choice_no_reply_could_have_creates_nothing(client, chosen, status, said):
    c, server = client
    r = c.post("/api/conversations", data={"text": "hello", "isolation": chosen})
    assert r.status_code == status and said in r.json()["detail"]
    assert list(server.conversations_home.glob("c-*")) == []


def test_a_conversation_moved_to_the_machine_takes_no_message_it_cannot_answer(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "hello"}).json()["slug"]
    conv = server.conversations_home / slug
    status = next((conv / "runs").glob("*/status.json"))
    status.write_text(status.read_text().replace("running", "finished"))
    assert c.patch(f"/api/conversations/{slug}", json={"isolation": "jail"}).status_code == 422
    assert c.patch(f"/api/conversations/{slug}",
                   json={"isolation": "vm"}).json()["updated"] == ["isolation"]
    assert yaml.safe_load((conv / "routine.yaml").read_text())["isolation"] == "vm"
    r = c.post(f"/api/conversations/{slug}/message", data={"text": "go on"})
    assert r.status_code == 409 and "NOT saved" in r.json()["detail"]
    assert not list((conv / "inbox").glob("msg-*.json"))
