"""The library's reminder store: a record's id is a path segment and is treated as one, a record
that cannot say whom it reaches reaches nobody, and the Library page can list and remove what is
there."""

from __future__ import annotations

import pytest

from helpers import reminder
from rsched.reminders import curated, store


@pytest.mark.parametrize("rid", ["../../../etc/passwd", "rem-../x", "notrem-1", "",
                                 "rem-a/b", "rem-" + "x" * 200])
def test_an_id_that_would_escape_the_store_is_refused(tmp_path, rid):
    """A curated record carries its own id and arrives by git sync or hand edit, so it is
    untrusted input to every path the store builds."""
    assert store.is_reminder_id(rid) is False
    with pytest.raises(ValueError, match="not a reminder id"):
        curated.global_path(tmp_path, rid)
    with pytest.raises(ValueError, match="not a reminder id"):
        curated.global_rel(rid)
    assert curated.delete_global(tmp_path, rid) is False       # never raises, never unlinks
    assert store.is_reminder_id(store.new_id("20260905-090000", set())) is True


def test_a_record_with_an_unusable_id_is_skipped(tmp_path):
    lib = tmp_path / "reminders"
    lib.mkdir()
    (lib / "evil.json").write_text(
        '{"id": "../../../../x", "regex": "^util:", "description": "d"}', encoding="utf-8")
    curated.write_global(lib, reminder(rid="rem-ok", regex="^util:ok", scope="global"))
    assert [r.id for r in curated.load_global(lib)] == ["rem-ok"]


def test_a_curated_record_that_cannot_say_whom_it_reaches_reaches_nobody(tmp_path):
    lib = tmp_path / "reminders"
    lib.mkdir()
    (lib / "rem-x.json").write_text(
        '{"id": "rem-x", "regex": "^util:x", "description": "d"}', encoding="utf-8")
    assert curated.load_global(lib) == []


def test_the_library_page_lists_the_curated_reminder_store(api_client):
    """The curator writes it and it reaches every routine it names, so the page must show
    what is in there and be able to take one out."""
    client, tmp_path = api_client
    home = tmp_path / "library" / "reminders"
    curated.write_global(home, reminder("rem-20260905-1", "^util:fs-ops mv ",
                                         "mv overwrites silently", scope="global"))
    body = client.get("/api/library").json()
    assert [r["id"] for r in body["reminders"]] == ["rem-20260905-1"]
    assert body["reminders"][0]["regex"] == "^util:fs-ops mv "
    assert body["reminders"][0]["reach"] == "universal"
    assert client.delete("/api/library/reminders/rem-20260905-1").status_code == 200
    assert client.get("/api/library").json()["reminders"] == []
    assert not curated.global_path(home, "rem-20260905-1").exists()


def test_removing_a_reminder_refuses_a_bad_id_and_a_missing_one(api_client):
    client, _tmp = api_client
    assert client.delete("/api/library/reminders/rem-nope").status_code == 404
    # an id is a path segment; one that is not a reminder id never reaches the filesystem
    assert client.delete("/api/library/reminders/notanid").status_code == 400


def test_the_library_page_is_told_when_a_curated_row_would_not_go(api_client, monkeypatch):
    c, _tmp = api_client
    home = c.app.state.server.reminders_home
    home.mkdir(parents=True, exist_ok=True)
    curated.write_global(home, reminder(rid="rem-1", regex="^util:a", desc="d", scope="global"))
    with monkeypatch.context() as broken:       # `undo` would also lift the hermetic home
        broken.setattr(curated, "delete_global", lambda _home, _rid: False)
        r = c.delete("/api/library/reminders/rem-1")
    assert r.status_code == 500 and "still in force" in r.json()["detail"]
    assert c.delete("/api/library/reminders/rem-1").status_code == 200
