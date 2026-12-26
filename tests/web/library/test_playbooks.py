"""Playbooks, the reusable briefs a conversation starts from: the store and its routes, what the linter
asks of one, the seed an instance installs, and distilling or revising one from a conversation
through the system model.
"""

from __future__ import annotations

import json

import pytest
import yaml

from rsched.authoring import playbook_distill
from rsched.config import ModelRef, ServerConfig
from rsched.core.paths import atomic_write_json
from rsched.endpoints import EndpointRegistry as _RealRegistry  # captured before any monkeypatch
from rsched.endpoints.base import Completion
from rsched.library import playbooks
from rsched.library.seed_sync import sync_seed_library_docs
from rsched.lint.documents import lint_playbook_text
from rsched.runs import conversations
from servers import authed_client, seeded_server

SEEDED = "research-and-report"


@pytest.fixture
def server(tmp_path):
    """A server on the shipped seed library."""
    return seeded_server(tmp_path, kinds=("workflows", "rules", "permissions", "playbooks"))


@pytest.fixture
def client(server):
    with authed_client(server) as c:

        async def fake_fire(cfg, *, reason="x"):
            ts = "20260714-120000"
            rd = cfg.dir / "runs" / ts
            rd.mkdir(parents=True, exist_ok=True)
            atomic_write_json(rd / "status.json",
                              {"run_id": f"{cfg.slug}:{ts}", "state": "running", "turn": 0})
            return f"{cfg.slug}:{ts}"

        async def fake_resume(cfg, ts, *, reason="x"):
            return f"{cfg.slug}:{ts}"

        c.app.state.runner.fire = fake_fire
        c.app.state.runner.resume = fake_resume
        yield c, server


class _ScriptedEndpoint:
    context_tokens = 200_000
    name = "scripted"
    multimodal = False

    def __init__(self, reply):
        self.reply = reply

    def complete(self, messages, *, model, schema=None, effort=None, **_):
        return Completion(text=json.dumps(self.reply),
                          parsed=self.reply if schema else None, usage={"in": 1, "out": 1})


def _patch_system_model(monkeypatch, reply):
    class _R(_RealRegistry):
        def __init__(self):
            super().__init__(ServerConfig())

        def get(self, name):
            return _ScriptedEndpoint(reply)

        def resolve(self, name):
            return self.get(name), ModelRef(endpoint="scripted", model="m", name=name or "system")

        def for_system(self):
            return self.resolve("system")

    monkeypatch.setattr("rsched.endpoints.EndpointRegistry", lambda server: _R())


_REPLY = {"slug": "clean-and-chart-a-dataset", "title": "Clean and chart a dataset",
          "when": "when you have a messy dataset to tidy and visualize",
          "tags": ["data", "charts"], "axis": "the dataset and chart type",
          "main": "## Parameters\n- `{{dataset}}` — the file to clean.\n\n## Instructions\n"
                  "1. Load and clean `{{dataset}}`.\n2. Chart it and save to artifacts/."}


def test_a_playbook_is_stored_listed_rewritten_and_deleted(server):
    home = server.libraries_home
    main = ("---\nslug: demo\ntitle: Demo\nwhen: when to use\ntags:\n- x\naxis: the thing\n"
            "updated: 2026-07-14\n---\n\n## Instructions\n1. do it\n")
    playbooks.write_playbook(home, "demo", main=main, details={"extra": "# extra\nlong stuff"})
    cat = {p["slug"]: p for p in playbooks.list_playbooks(home)}
    assert cat["demo"]["title"] == "Demo" and cat["demo"]["when"] == "when to use"
    assert cat["demo"]["details"] == ["extra.md"]
    pb = playbooks.read_playbook(home, "demo")
    assert "## Instructions" in pb["body"] and pb["details"]["extra.md"].startswith("# extra")
    # a rewrite of the brief alone leaves its detail files
    playbooks.write_playbook(home, "demo", main=pb["content"].replace("do it", "do it well"))
    assert playbooks.read_playbook(home, "demo")["details"]["extra.md"].startswith("# extra")
    assert playbooks.unique_slug(home, "demo") == "demo-2"
    assert playbooks.delete_playbook(home, "demo")
    assert playbooks.read_playbook(home, "demo") is None


def test_a_detail_name_never_leaves_its_playbook(server):
    home = server.libraries_home
    playbooks.write_playbook(home, "d", main="---\nslug: d\n---\n\n## Instructions\n1. x",
                             details={"note": "hi"})
    assert playbooks.read_detail(home, "d", "note.md") == "hi\n"
    assert playbooks.read_detail(home, "d", "../../routine.yaml") is None


def test_a_slug_that_is_not_one_never_leaves_the_playbooks_dir(server):
    """`<playbooks>/..` is the library itself, history included, and a delete removes the tree."""
    home = server.libraries_home
    (home / "MAIN.md").write_text("---\nslug: root\n---\n\nnot a playbook\n", encoding="utf-8")
    for bad in ("..", ".", "../rules", "a/../.."):
        assert playbooks.delete_playbook(home, bad) is False
        assert playbooks.read_playbook(home, bad) is None
        assert playbooks.read_detail(home, bad, "MAIN.md") is None
        with pytest.raises(ValueError):
            playbooks.write_playbook(home, bad, main="---\nslug: x\n---\n\nx\n")
    assert (home / "rules").is_dir() and (home / "playbooks").is_dir()
    assert (home / "MAIN.md").read_text(encoding="utf-8").endswith("not a playbook\n")


def test_the_linter_names_everything_a_playbook_lacks():
    probs = lint_playbook_text("---\ntitle: X\ntags: []\n---\nno instructions here",
                               filename="x/MAIN.md")
    assert any("slug" in p for p in probs)
    assert any("axis" in p for p in probs)
    assert any("tag" in p for p in probs)
    assert any("Instructions" in p for p in probs)


def test_an_instance_installs_the_seed_playbook_once_and_it_lints_clean(tmp_path):
    lib = tmp_path / "lib"
    (lib / "workflows").mkdir(parents=True)
    (lib / "rules").mkdir()
    sync_seed_library_docs(lib, routines_home=tmp_path)
    main = (lib / "playbooks" / SEEDED / "MAIN.md").read_text(encoding="utf-8")
    assert lint_playbook_text(main, filename=f"{SEEDED}/MAIN.md") == []
    assert sync_seed_library_docs(lib, routines_home=tmp_path) == 0


def test_a_conversation_is_distilled_into_a_playbook_that_lints_and_can_be_revised(server, monkeypatch):
    d = conversations.create_conversation(server, slug="c-x",
                                     first_message="Clean up the CSV in data/ and chart it")
    run = d / "runs" / "20260714-100000"
    run.mkdir(parents=True)
    (run / "transcript.jsonl").write_text("\n".join(json.dumps(e) for e in [
        {"type": "assistant_action", "payload": {"kind": "util", "name": "xlsx-pdf", "say": "charting"}},
        {"type": "finish", "payload": {"status": "ok", "summary": "Cleaned and charted."}},
    ]) + "\n")

    _patch_system_model(monkeypatch, _REPLY)
    pb = playbook_distill.distill_playbook(server, d)
    assert pb["slug"] == "clean-and-chart-a-dataset" and pb["details"] == {}
    main_text, _ = playbook_distill.materialize(pb)
    assert lint_playbook_text(main_text, filename="x/MAIN.md") == []

    _patch_system_model(monkeypatch, {**_REPLY, "main": _REPLY["main"] + "\n3. Save chart to artifacts/."})
    pb2 = playbook_distill.revise_playbook(server, d, main_text, pb["slug"])
    assert pb2["slug"] == pb["slug"] and "artifacts/" in pb2["main_body"]


def test_a_distilled_playbook_without_a_brief_is_refused(server, monkeypatch):
    conv = conversations.create_conversation(server, slug="c-empty", first_message="do a thing")
    _patch_system_model(monkeypatch, {**_REPLY, "main": ""})
    with pytest.raises(ValueError):
        playbook_distill.distill_playbook(server, conv)


def test_a_playbook_is_served_in_the_library_in_its_own_list_and_by_itself(client):
    c, _ = client
    lib = c.get("/api/library").json()
    assert any(p["slug"] == "research-and-report" for p in lib["playbooks"])
    pbs = c.get("/api/playbooks").json()["playbooks"]
    assert any(p["slug"] == "research-and-report" for p in pbs)
    d = c.get("/api/playbooks/research-and-report").json()
    assert "## Instructions" in d["content"]
    assert c.get("/api/playbooks/nope").status_code == 404


def test_a_playbook_is_edited_through_the_linter_and_deleted_whole(client):
    c, server = client
    home = server.libraries_home
    pb = playbooks.read_playbook(home, "research-and-report")

    assert c.get("/api/playbooks/research-and-report/detail/nope.md").status_code == 404
    playbooks.write_playbook(home, "research-and-report", main=pb["content"],
                             details={"sources.md": "# sources\n- example"})
    got = c.get("/api/playbooks/research-and-report/detail/sources.md").json()
    assert got["content"].startswith("# sources")

    assert c.put("/api/playbooks/research-and-report",
                 json={"content": "not a playbook at all"}).status_code == 422
    edited = pb["content"].replace("## Instructions", "## Instructions\n\n1. Be thorough.", 1)
    r = c.put("/api/playbooks/research-and-report", json={"content": edited})
    assert r.status_code == 200, r.text
    assert "Be thorough." in playbooks.read_playbook(home, "research-and-report")["content"]
    assert c.put("/api/playbooks/ghost", json={"content": edited}).status_code == 404

    assert c.delete("/api/playbooks/research-and-report").json()["ok"] is True
    assert c.get("/api/playbooks/research-and-report").status_code == 404
    assert all(p["slug"] != "research-and-report"
               for p in c.get("/api/playbooks").json()["playbooks"])
    assert c.delete("/api/playbooks/research-and-report").status_code == 404


@pytest.mark.parametrize("segment", ["%2E%2E", "%2E"])
def test_a_dot_segment_is_not_a_playbook(client, segment):
    """`..` names the library itself and `.` every playbook. Percent-encoded, either survives the
    client's normalisation and reaches the route as it is."""
    c, server = client
    home = server.libraries_home
    assert c.delete(f"/api/playbooks/{segment}").status_code == 404
    assert c.put(f"/api/playbooks/{segment}", json={"content": "x"}).status_code == 404
    assert c.get(f"/api/playbooks/{segment}").status_code == 404
    assert c.get(f"/api/playbooks/{segment}/detail/README.md").status_code == 404
    assert (home / "workflows").is_dir() and (home / "rules").is_dir()
    assert (home / "playbooks" / "research-and-report" / "MAIN.md").is_file()


def test_a_conversation_started_from_a_playbook_carries_its_brief_and_the_message(client):
    c, server = client
    r = c.post("/api/conversations",
               data={"text": "topic: local LLM inference", "playbook": "research-and-report"})
    assert r.status_code == 200, r.text
    slug = r.json()["slug"]
    conv = server.conversations_home / slug
    instr = (conv / "instruction.md").read_text()
    assert "Research a topic" in instr and "local LLM inference" in instr
    raw = yaml.safe_load((conv / "routine.yaml").read_text())
    assert raw["playbook"]["slug"] == "research-and-report"
    assert c.get(f"/api/conversations/{slug}").json()["playbook"] == "research-and-report"


def test_a_playbook_alone_is_enough_to_start_a_conversation(client):
    c, server = client
    r = c.post("/api/conversations", data={"playbook": "research-and-report"})
    assert r.status_code == 200, r.text
    instr = (server.conversations_home / r.json()["slug"] / "instruction.md").read_text()
    assert "Research a topic" in instr and "none given" in instr


def test_a_conversation_from_nothing_is_refused(client):
    c, _ = client
    assert c.post("/api/conversations", data={"text": "  "}).status_code == 400


def test_a_conversation_is_saved_as_a_new_playbook(client, monkeypatch):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "clean a csv"}).json()["slug"]
    conv = server.conversations_home / slug
    (conv / "runs" / "20260714-120000").mkdir(parents=True, exist_ok=True)
    (conv / "runs" / "20260714-120000" / "transcript.jsonl").write_text(
        json.dumps({"type": "finish", "payload": {"status": "ok", "summary": "done"}}) + "\n")
    _patch_system_model(monkeypatch, _REPLY)
    r = c.post(f"/api/conversations/{slug}/playbook")
    assert r.status_code == 200, r.text
    assert r.json()["slug"] == "clean-and-chart-a-dataset"
    assert playbooks.read_playbook(server.libraries_home, "clean-and-chart-a-dataset") is not None


def test_a_conversation_updates_the_playbook_it_came_from(client, monkeypatch):
    c, server = client
    slug = c.post("/api/conversations",
                  data={"text": "about X", "playbook": "research-and-report"}).json()["slug"]
    conv = server.conversations_home / slug
    (conv / "runs" / "20260714-120000").mkdir(parents=True, exist_ok=True)
    (conv / "runs" / "20260714-120000" / "transcript.jsonl").write_text(
        json.dumps({"type": "finish", "payload": {"summary": "done"}}) + "\n")
    reply = {"slug": "research-and-report", "title": "Research a topic and deliver a cited report",
             "when": "when to research", "tags": ["research"], "axis": "the topic",
             "main": "## Instructions\n1. search\n2. corroborate\n3. NEW verification step"}
    _patch_system_model(monkeypatch, reply)
    r = c.put(f"/api/conversations/{slug}/playbook")
    assert r.status_code == 200, r.text
    updated = playbooks.read_playbook(server.libraries_home, "research-and-report")["content"]
    assert "NEW verification step" in updated


def test_a_conversation_from_no_playbook_has_none_to_update(client):
    c, _server = client
    slug = c.post("/api/conversations", data={"text": "no playbook here"}).json()["slug"]
    assert c.put(f"/api/conversations/{slug}/playbook").status_code == 400


def test_distilled_slug_follows_the_one_slug_rule():
    """One title must not become two slugs, one for a routine and one for a playbook. Only the default
    and the cap are the playbook's own."""
    assert playbook_distill._slugify("Deep  --  Research") == "deep-research"
    assert playbook_distill._slugify("") == "playbook"
    assert len(playbook_distill._slugify("x" * 200)) == 60
