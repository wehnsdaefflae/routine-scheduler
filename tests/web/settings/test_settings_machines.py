"""Settings → Machines CRUD (web/settings/machines.py): a save writes what the form sent and
keeps what it did not, the catalog name is validated, a delete names what it cannot find."""

from __future__ import annotations

import yaml

GPU = {"name": "gpu", "host": "gpu.lan", "user": "agent", "key_var": "GPU_KEY",
       "share": "/srv/shared", "description": "the GPU box", "tags": ["gpu"]}


def _saved(c) -> dict:
    return yaml.safe_load(c.app.state.server.source.read_text(encoding="utf-8"))["machines"]


def test_an_edit_keeps_the_fields_the_form_does_not_send(api_client):
    """`exclusive` (one job at a time, a QUEUE on the box) is set in config.yaml — the form
    has no control for it, so an ordinary edit never sends it. Every save used to write the
    model's default for it, so renaming a GPU box's description silently stopped its queue."""
    c, _ = api_client
    assert c.put("/api/settings/machines/gpu", json={**GPU, "exclusive": True}).status_code == 200
    r = c.put("/api/settings/machines/gpu",
              json={**GPU, "description": "the big GPU box", "share": ""})
    assert r.status_code == 200, r.text
    live = c.app.state.server.machines["gpu"]
    assert live.exclusive is True
    assert live.description == "the big GPU box"
    assert live.share == ""                     # a field the form DID send, emptied, is cleared
    raw = _saved(c)["gpu"]
    assert raw["exclusive"] is True and "share" not in raw


def test_a_new_machine_needs_a_catalog_name_host_and_user(api_client):
    c, _ = api_client
    assert c.put("/api/settings/machines/GPU", json=GPU).status_code == 400
    assert c.put("/api/settings/machines/gpu", json={**GPU, "host": " "}).status_code == 400
    assert c.put("/api/settings/machines/gpu", json=GPU).status_code == 200
    assert _saved(c)["gpu"]["host"] == "gpu.lan"


def test_delete_removes_one_and_names_a_missing_one(api_client):
    c, _ = api_client
    c.put("/api/settings/machines/gpu", json=GPU)
    assert c.delete("/api/settings/machines/gpu").status_code == 200
    assert "gpu" not in c.app.state.server.machines
    assert c.delete("/api/settings/machines/gpu").status_code == 404


def test_a_row_reports_what_the_box_said_about_its_login(api_client):
    """`privileged` is None until a test probed the box (which counts as root), then the
    box's own answer with its reason."""
    from rsched.machines import privilege

    c, _ = api_client
    c.put("/api/settings/machines/gpu", json=GPU)
    (row,) = c.get("/api/settings/machines").json()["machines"]
    assert row["privileged"] is None and row["privilege_why"] == ""
    server = c.app.state.server
    privilege.record(server.routines_home, "gpu", server.machines["gpu"],
                     privileged=True, why="member of sudo")
    (row,) = c.get("/api/settings/machines").json()["machines"]
    assert row["privileged"] is True and row["privilege_why"] == "member of sudo"


def test_the_key_mark_is_read_through_the_store_module(api_client, monkeypatch):
    """A name bound at import would escape a test's patch of the store and read the real one."""
    c, _ = api_client
    c.put("/api/settings/machines/gpu", json=GPU)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {"GPU_KEY": "PEM"})
    assert c.get("/api/settings/machines").json()["machines"][0]["has_key"] is True
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    assert c.get("/api/settings/machines").json()["machines"][0]["has_key"] is False
