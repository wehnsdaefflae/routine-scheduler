"""The artifact panel: a routine's deliverables listed, served raw and never cached, and deleted, all
three under one definition of what a deliverable is, so a row that is shown can be opened and
removed.
"""

from __future__ import annotations

import os

import pytest

from rsched.web.files import artifacts
from run_builders import mk_run

LIST = "/api/routines/apir/artifacts"


@pytest.fixture
def panel(api_client, make_routine):
    """(client, routine dir) of a routine with a file in each deliverable dir, and beside them the
    working state and rendering intermediates that are no deliverables."""
    client, _ = api_client
    base = make_routine(slug="apir")
    for age, (rel, text) in enumerate({
            "artifacts/a.html": "<p>a</p>", "reports/r.md": "# r", "output/o.json": '{"ok": 1}',
            "state/scratch.json": "{}", "reports/build/page-1.png": "x",
            "artifacts/.cache/x.md": "x"}.items()):
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (1_000_000 - age, 1_000_000 - age))
    return client, base


def _get(client, path: str):
    return client.get("/api/routines/apir/artifact", params={"path": path})


def _delete(client, path: str):
    return client.delete(LIST, params={"path": path})


def test_every_deliverable_dir_is_listed_newest_first(panel):
    client, _ = panel
    assert client.get(LIST).json() == [
        {"path": "artifacts/a.html", "name": "a.html", "size": 8, "mtime": 1_000_000},
        {"path": "reports/r.md", "name": "r.md", "size": 3, "mtime": 999_999},
        {"path": "output/o.json", "name": "o.json", "size": 9, "mtime": 999_998}]


def test_a_listed_file_can_be_opened_and_removed_and_nothing_else_can(panel):
    client, base = panel
    for row in client.get(LIST).json():
        path = row["path"]
        assert _get(client, path).content == (base / path).read_bytes()
        assert _delete(client, path).json() == {"ok": True, "deleted": path}
        assert not (base / path).exists()
        assert _get(client, path).status_code == _delete(client, path).status_code == 404
    assert client.get(LIST).json() == []
    for path in ("state/scratch.json", "routine.yaml"):
        assert _get(client, path).status_code == _delete(client, path).status_code == 400
        assert (base / path).exists()


@pytest.mark.parametrize("url", ["/api/routines/apir/artifact",
                                 "/api/runs/apir:20260707-081500/file"])
def test_a_served_file_keeps_its_bytes_type_name_and_freshness(panel, url):
    """A run rewrites a deliverable in place under the same name, so a client's cached copy would
    hide the new one while the run records it as delivered."""
    client, base = panel
    mk_run(base, "20260707-081500", "finished")
    for text in ('{"ok": 1}', '{"ok": 2, "more": true}'):
        (base / "output" / "o.json").write_text(text, encoding="utf-8")
        r = client.get(url, params={"path": "output/o.json"})
        assert (r.status_code, r.text) == (200, text)
        assert r.headers["content-type"].startswith("application/json")
        assert r.headers["content-length"] == str(len(text))
        assert "no-store" in r.headers["cache-control"]
        assert 'filename="o.json"' in r.headers["content-disposition"]
    assert _get(client, "artifacts/a.html").headers["content-type"].startswith("text/html")


def test_a_deliverable_that_vanishes_during_the_listing_is_left_out(tmp_path, monkeypatch):
    """A run rewrites its deliverables while the panel lists them."""
    (tmp_path / "artifacts").mkdir()
    kept, gone = tmp_path / "artifacts" / "kept.md", tmp_path / "artifacts" / "gone.md"
    kept.write_text("x", encoding="utf-8")
    monkeypatch.setattr(type(tmp_path), "rglob", lambda _self, _pattern: iter([gone, kept]))
    monkeypatch.setattr(type(tmp_path), "is_file", lambda _self: True)
    assert [row["name"] for row in artifacts.list_artifacts(tmp_path)] == ["kept.md"]


def test_a_binary_recipe_file_is_a_legible_400(panel):
    """The recipe editor's read is JSON text, not the raw route."""
    client, base = panel
    (base / "blob.bin").write_bytes(b"\xff\xfe\x00binary")
    r = client.get("/api/routines/apir/file", params={"path": "blob.bin"})
    assert r.status_code == 400 and "not a UTF-8 text file" in r.json()["detail"]
