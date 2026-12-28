"""The job store's one-shot move out of `state/`."""

from __future__ import annotations

import json

import pytest

from rsched.fleet import jobs
from rsched.fleet.jobs_migration import migrate_stores
from rsched.git import libgit

STORE = {"version": 1, "jobs": [{"id": "alpha", "title": "A"}], "deleted": [], "run": {}}


def _old(home, slug, doc):
    path = home / slug / "state" / "jobs.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


@pytest.mark.parametrize("tracked", [True, False])
def test_a_store_moves_once_and_the_move_is_committed(tmp_path, tracked):
    old = _old(tmp_path, "alpha", STORE)
    routine = tmp_path / "alpha"
    libgit.init_repo(routine)
    if tracked:
        libgit.commit(routine, "as it was", routines_home=tmp_path)

    assert migrate_stores(tmp_path) == [f"{tmp_path.name}/alpha"]

    assert not old.exists()
    assert [job["id"] for job in jobs.load(routine)["jobs"]] == ["alpha"]
    assert libgit.git(routine, "status", "--porcelain").stdout == ""
    assert migrate_stores(tmp_path) == []


def test_a_routines_own_file_of_that_name_stays(tmp_path):
    old = _old(tmp_path, "alpha", {"jobs": "mine"})
    assert migrate_stores(tmp_path) == []
    assert old.is_file() and not jobs.store_path(tmp_path / "alpha").exists()


def test_a_store_already_in_the_new_place_is_not_overwritten(tmp_path):
    old = _old(tmp_path, "alpha", STORE)
    jobs.save(tmp_path / "alpha", jobs.empty())
    assert migrate_stores(tmp_path) == []
    assert old.is_file() and jobs.load(tmp_path / "alpha")["jobs"] == []


def test_a_conversations_store_moves_too(tmp_path):
    _old(tmp_path / "conversations", "c-1", STORE)
    assert migrate_stores(tmp_path / "routines", tmp_path / "conversations") \
        == ["conversations/c-1"]
