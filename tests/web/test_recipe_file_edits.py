"""`PUT /api/routines/{slug}/file`: a hand edit of the recipe lands at once, waits for the end of
a running run, and never reaches a file that has a validated owner.
"""

from __future__ import annotations

import pytest

from rsched.settings import pending_edits
from run_builders import mk_run


@pytest.fixture
def routine(api_client, make_routine):
    """(client, the routine's dir) of the one routine `apir`."""
    client, _ = api_client
    return client, make_routine(slug="apir")


def _put(client, path: str, content: str):
    return client.put("/api/routines/apir/file", json={"path": path, "content": content})


@pytest.mark.parametrize("path", ["main.md", "stages/plan.md", ".memory/note.md"])
def test_an_edit_of_an_idle_routine_lands_at_once(routine, path):
    client, d = routine
    r = _put(client, path, "# new\n")
    assert r.status_code == 200, r.text
    assert "queued" not in r.json()
    assert (d / path).read_text() == "# new\n"
    assert pending_edits.pending_count(d.parent, "apir") == 0


def test_an_edit_during_a_run_waits_for_its_end(routine):
    """The run reads its stages as it goes, so the file may not move under it."""
    client, d = routine
    mk_run(d, "20260708-090000", "running")
    before = (d / "main.md").read_text()
    for path in ("main.md", "stages/x.md"):
        r = _put(client, path, "queued!")
        assert r.status_code == 200, r.text
        assert r.json()["queued"] is True
    assert (d / "main.md").read_text() == before
    assert not (d / "stages" / "x.md").exists()
    assert pending_edits.pending_count(d.parent, "apir") == 2

    applied = pending_edits.apply_pending(d, d.parent, "apir")
    assert [row["ok"] for row in applied] == [True, True]
    assert pending_edits.pending_count(d.parent, "apir") == 0
    assert (d / "main.md").read_text() == (d / "stages" / "x.md").read_text() == "queued!"


@pytest.mark.parametrize(("path", "owner"), [
    ("routine.yaml", "PATCH"), ("state/finish-line.json", "finish-line"),
    (".memory/INDEX.md", "engine"), ("LEDGER.md", "engine"), (".ledger/2026-11.md", "engine"),
    ("runs/2026-01-01T000000/status.json", "engine"), ("inbox/msg-x.json", "message")])
def test_a_file_with_an_owner_is_refused_and_the_owner_named(routine, path, owner):
    """A config written through here would skip the validation, the permission floor and the
    signal to a live run."""
    client, d = routine
    target = d / path
    before = target.read_bytes() if target.exists() else None
    r = _put(client, path, "x")
    assert r.status_code == 400
    assert owner in r.json()["detail"]
    assert (target.read_bytes() if target.exists() else None) == before
