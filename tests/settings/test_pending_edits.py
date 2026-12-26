"""A page's edits made while a run was active wait in a spool and land when it ends: in the order they
were made, each on its own, and one that fails never holds up the rest."""

from __future__ import annotations

import pytest

from rsched.core import spool
from rsched.git import libgit
from rsched.settings import pending_edits


@pytest.fixture
def d(tmp_path):
    """The routine `r`, whose routines home and spool are `tmp_path`."""
    (tmp_path / "r" / "stages").mkdir(parents=True)
    (tmp_path / "r" / "routine.yaml").write_text("enabled: true\n", encoding="utf-8")
    return tmp_path / "r"


@pytest.mark.parametrize("kind", ["bogus_kind", "trigger_create"])
def test_an_edit_nothing_could_apply_is_never_spooled(tmp_path, kind):
    with pytest.raises(ValueError, match=kind):
        pending_edits.queue(tmp_path, "r", kind, {})
    assert pending_edits.pending_count(tmp_path, "r") == 0


def test_an_edit_that_fails_is_reported_and_the_rest_still_land(d, tmp_path):
    """Left in the spool, it would fail at the end of every later run with everything behind it
    stuck. The spool may hold a kind whose applier is gone, or an edit missing what it needs."""
    for kind in ("trigger_create", "trigger_update", "trigger_delete"):
        spool.write(tmp_path, "pending-edits", "r",
                    {"kind": kind, "payload": {"trigger_id": "hk"}, "ts": "t"}, prefix="pe")
    pending_edits.queue(tmp_path, "r", "file", {"content": "no path"})
    pending_edits.queue(tmp_path, "r", "file", {"path": "stages/ok.md", "content": "good"})
    rows = pending_edits.apply_pending(d, tmp_path, "r")
    assert [r["ok"] for r in rows] == [False] * 4 + [True]
    assert ["unknown edit kind" in r["error"] for r in rows[:4]] == [True] * 3 + [False]
    assert "KeyError" in rows[3]["error"]
    assert pending_edits.pending_count(tmp_path, "r") == 0
    assert (d / "stages" / "ok.md").read_text(encoding="utf-8") == "good"
    assert (d / "routine.yaml").read_text(encoding="utf-8") == "enabled: true\n"


def test_an_edit_is_committed_with_its_own_file_alone(d, tmp_path):
    """Whatever a run left lying around is not part of what the user changed."""
    libgit.init_repo(d)
    (d / "stages" / "export.md").write_text("first\n", encoding="utf-8")
    libgit.commit(d, "seed", routines_home=tmp_path)
    (d / "state").mkdir()
    (d / "state" / "status.json").write_text('{"runs": 3}\n', encoding="utf-8")
    (d / "stages" / "unrelated.md").write_text("not part of this edit\n", encoding="utf-8")
    pending_edits.apply_file(d, {"path": "stages/export.md", "content": "second\n"}, tmp_path,
                             queued=True)
    named = libgit.git(d, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert named == ["stages/export.md"]
    assert (d / "stages" / "export.md").read_text(encoding="utf-8") == "second\n"


def test_a_replayed_file_is_swapped_in_whole(d, tmp_path):
    """Written in place, a starting run could read half a recipe. A swapped file is a new inode."""
    recipe = d / "main.md"
    recipe.write_text("old recipe\n", encoding="utf-8")
    before = recipe.stat().st_ino
    pending_edits.queue(tmp_path, "r", "file", {"path": "main.md", "content": "new recipe\n"})
    assert pending_edits.apply_pending(d, tmp_path, "r")[0]["ok"] is True
    assert recipe.read_text(encoding="utf-8") == "new recipe\n"
    assert recipe.stat().st_ino != before


def test_edits_land_in_the_order_they_were_made(tmp_path):
    """A burst within one second included, which a name of time and chance would shuffle."""
    queued = [pending_edits.queue(tmp_path, "r", "file",
                                  {"path": f"stages/f{i}.md", "content": str(i)})
              for i in range(8)]
    assert pending_edits.pending(tmp_path, "r") == queued


def test_with_nothing_waiting_nothing_happens(d, tmp_path):
    assert pending_edits.apply_pending(d, tmp_path, "r") == []
