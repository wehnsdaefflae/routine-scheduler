"""Editing a conversation's config from its header: bindings, folders, models, machines and
permission layers, at any time, for the next reply."""

from __future__ import annotations

import json

import pytest
import yaml

from decision_builders import quiet_runner_client, tiny_window_model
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


def test_conversation_patch_forbids_unknown_keys(client):
    c, _srv = client
    slug = c.post("/api/conversations", data={"text": "hello"}).json()["slug"]
    r = c.patch(f"/api/conversations/{slug}", json={"titel": "typo"})
    assert r.status_code == 422 and "titel" in str(r.json()["detail"])
    assert c.patch(f"/api/conversations/{slug}",
                   json={"title": "Real title"}).status_code == 200


def test_conversation_connections_binding(client):
    """The binding lands where the engine reads the token from and the page reads it back; an
    unknown provider is refused."""
    c, server = client
    slug = c.post("/api/conversations", data={"text": "read my google contacts"}).json()["slug"]
    # detail exposes the (empty) connections map so the card can render current bindings
    assert c.get(f"/api/conversations/{slug}").json()["connections"] == {}
    # bind a Google connection (existence of the account is NOT required — bind ahead of connecting)
    r = c.patch(f"/api/conversations/{slug}", json={"connections": {"google": "me@example.com"}})
    assert r.status_code == 200 and "connections" in r.json()["updated"]
    # it landed in routine.yaml (where the engine's _connection_env reads it)
    import yaml
    raw = yaml.safe_load((server.conversations_home / slug / "routine.yaml").read_text())
    assert raw["connections"] == {"google": "me@example.com"}
    # and the detail response echoes it back for the card
    assert c.get(f"/api/conversations/{slug}").json()["connections"] == {"google": "me@example.com"}
    # unknown provider is rejected, same as a routine
    assert c.patch(f"/api/conversations/{slug}",
                   json={"connections": {"nope": "x"}}).status_code == 400
    # an empty account label is rejected
    assert c.patch(f"/api/conversations/{slug}",
                   json={"connections": {"google": ""}}).status_code == 400


def test_patch_workdir_preserves_granted_roots(client):
    """The workdir is the FIRST write root by convention, so changing it replaces that slot and
    no other folder grant."""

    c, server = client
    slug = c.post("/api/conversations", data={
        "text": "t", "workdir": "~/projects/x",
        "fs_write_roots": json.dumps(["/srv/videos"])}).json()["slug"]
    conv_dir = server.conversations_home / slug
    r = c.patch(f"/api/conversations/{slug}", json={"workdir": "~/projects/y"})
    assert r.status_code == 200, r.text
    raw = yaml.safe_load((conv_dir / "routine.yaml").read_text())
    assert raw["fs_write_roots"] == ["~/projects/y", "/srv/videos"]
    assert raw["fs_read_roots"] == ["~/projects/y", "/srv/videos"]
    # clearing the workdir keeps the granted root
    c.patch(f"/api/conversations/{slug}", json={"workdir": ""})
    raw = yaml.safe_load((conv_dir / "routine.yaml").read_text())
    assert raw["fs_write_roots"] == ["/srv/videos"]


def test_patch_folder_access_lists(client):
    """Each list replaces the stored one whole, an empty one clears it, and a blank entry is
    refused."""
    c, server = client
    slug = c.post("/api/conversations", data={
        "text": "t", "workdir": "~/projects/x"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    r = c.patch(f"/api/conversations/{slug}", json={
        "fs_read_roots": ["~/datasets", " /srv/media "],
        "fs_write_roots": ["~/projects/x", "/srv/out"]})
    assert r.status_code == 200, r.text
    assert set(r.json()["updated"]) == {"fs_read_roots", "fs_write_roots"}
    raw = yaml.safe_load((conv_dir / "routine.yaml").read_text())
    assert raw["fs_read_roots"] == ["~/datasets", "/srv/media"]     # stripped
    assert raw["fs_write_roots"] == ["~/projects/x", "/srv/out"]
    # the detail payload reflects the saved lists (what the editors re-open on)
    d = c.get(f"/api/conversations/{slug}").json()
    assert d["fs_read_roots"] == ["~/datasets", "/srv/media"]
    assert d["fs_write_roots"] == ["~/projects/x", "/srv/out"]
    # a blank entry is refused before anything lands on disk
    assert c.patch(f"/api/conversations/{slug}",
                   json={"fs_write_roots": ["  "]}).status_code == 400
    raw = yaml.safe_load((conv_dir / "routine.yaml").read_text())
    assert raw["fs_write_roots"] == ["~/projects/x", "/srv/out"]
    # an empty list clears the grants entirely
    assert c.patch(f"/api/conversations/{slug}",
                   json={"fs_write_roots": []}).status_code == 200
    raw = yaml.safe_load((conv_dir / "routine.yaml").read_text())
    assert raw["fs_write_roots"] == []


def test_a_conversation_is_never_granted_a_credential_store(client):
    """Its replies run the same utils in the same jail as a routine's, so the composer and the
    header refuse the stores the routine PATCH refuses, the workdir included."""

    c, server = client
    store = "~/.config/routine-scheduler"
    for field, value in (("fs_read_roots", json.dumps(["~/datasets", store])),
                         ("fs_write_roots", json.dumps(["~/.ssh"])),
                         ("workdir", "~/.credentials")):
        r = c.post("/api/conversations", data={"text": "x", field: value})
        assert r.status_code == 400, (field, r.text)
        assert "credential store" in r.json()["detail"]
    assert not list(server.conversations_home.glob("*/routine.yaml"))   # nothing landed

    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    path = server.conversations_home / slug / "routine.yaml"
    before = path.read_text()
    for body in ({"fs_read_roots": ["~/datasets", store]}, {"fs_write_roots": ["~/.ssh"]},
                 {"workdir": "~"}):           # a root CONTAINING a store is one too
        r = c.patch(f"/api/conversations/{slug}", json=body)
        assert r.status_code == 400, (body, r.text)
        assert "credential store" in r.json()["detail"]
    assert path.read_text() == before


def test_model_change_refuses_impossible_window(client):
    c, server = client
    tiny_window_model(server)
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    r = c.patch(f"/api/conversations/{slug}",
                json={"models": {"main": "tiny", "tool_call": "tiny"}})
    assert r.status_code == 400
    assert "cannot run a single turn" in r.json()["detail"]
    raw = yaml.safe_load((server.conversations_home / slug / "routine.yaml").read_text())
    assert "models" not in raw                     # nothing landed on the config
    ok = c.patch(f"/api/conversations/{slug}",
                 json={"models": {"main": "m", "tool_call": "m"}})
    assert ok.status_code == 200


def test_detail_and_settings_pickers_carry_window_meta(client):
    """Both pickers label and disable a model by the same derived window."""
    c, server = client
    tiny_window_model(server)
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    meta = c.get(f"/api/conversations/{slug}").json()["catalog_meta"]
    assert meta["m"]["fit"] in ("ok", "tight") and meta["m"]["input_ceiling_tokens"] > 0
    assert meta["tiny"]["fit"] == "impossible"
    assert meta["tiny"]["context_tokens"] == 16_384
    by_name = {m["name"]: m for m in c.get("/api/settings/models").json()["models"]}
    assert by_name["tiny"]["window"]["fit"] == "impossible"
    assert by_name["m"]["window"] == meta["m"]


def test_patch_and_permissions(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    ts = "20260712-120000"
    atomic_write_json(conv_dir / "runs" / ts / "status.json",
                      {"run_id": f"{slug}:{ts}", "state": "finished", "turn": 1})
    r = c.patch(f"/api/conversations/{slug}",
                json={"title": "My repo work", "tags": ["repo", "ci"],
                      "workdir": "~/projects/x", "budgets": {"max_turns": 20}})
    assert r.status_code == 200, r.text
    raw = yaml.safe_load((conv_dir / "routine.yaml").read_text())
    assert raw["name"] == "My repo work" and raw["tags"] == ["repo", "ci"]
    assert raw["fs_write_roots"] == ["~/projects/x"] and raw["budgets"]["max_turns"] == 20
    r = c.put(f"/api/conversations/{slug}/permissions",
              json={"active": ["darknet", "shell", "not-a-permission"]})
    assert r.json()["active"] == ["darknet", "shell"]


def test_settings_editable_while_active(client):
    """Each reply reads its config when it starts, so an edit during one lands on the next and is
    never a 409."""
    c, _server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    # fake fire leaves the run 'running' → the conversation counts as active
    assert c.patch(f"/api/conversations/{slug}",
                   json={"budgets": {"max_turns": -1}}).status_code == 200
    r = c.put(f"/api/conversations/{slug}/permissions", json={"active": ["shell"]})
    assert r.status_code == 200 and r.json()["active"] == ["shell"]


def test_capabilities_floored_to_held_permissions(client):
    """A gated capability is only the means of a held permission: asked for without one it is
    dropped, while the confirm level, the user's own policy, stays."""
    c, _server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    r = c.put(f"/api/conversations/{slug}/permissions",
              json={"active": [], "capabilities": {"actions": ["write_util"], "confirm": "never"}})
    assert r.status_code == 200, r.text
    assert r.json()["capabilities"]["actions"] == []          # orphan capability floored away
    r = c.put(f"/api/conversations/{slug}/permissions",
              json={"active": ["util-authoring"],
                    "capabilities": {"actions": [], "confirm": "creations"}})
    assert r.status_code == 200, r.text
    caps = r.json()["capabilities"]
    assert "write_util" in caps["actions"] and caps["confirm"] == "creations"


def test_conversation_machines_bind_and_validate(client):
    """A binding outside the catalog would resolve to nothing at run time, so it fails at the
    click."""
    from rsched.config import MachineConfig

    c, server = client
    mac = MachineConfig(host="10.0.0.9", user="rs", description="RTX 4090")
    mac.name = "gpu-box"
    server.machines["gpu-box"] = mac
    slug = c.post("/api/conversations", data={"text": "train the model"}).json()["slug"]
    detail = c.get(f"/api/conversations/{slug}").json()
    assert detail["machines"] == []
    assert [m["name"] for m in detail["machine_catalog"]] == ["gpu-box"]
    r = c.patch(f"/api/conversations/{slug}", json={"machines": ["gpu-box"]})
    assert r.status_code == 200, r.text
    raw = yaml.safe_load(
        (server.conversations_home / slug / "routine.yaml").read_text(encoding="utf-8"))
    assert raw["machines"] == ["gpu-box"]
    assert c.get(f"/api/conversations/{slug}").json()["machines"] == ["gpu-box"]
    r = c.patch(f"/api/conversations/{slug}", json={"machines": ["ghost"]})
    assert r.status_code == 400 and "Settings" in r.json()["detail"]
