"""Where a message goes when the routine it is addressed to reads nothing: to the routine that carries
the work now, then to those that fire, store or are tagged alike."""

from __future__ import annotations

import json

import pytest
import yaml

from helpers import run_context
from rsched.engine.files.write import do_write_file
from rsched.fleet import jobs, lanes, sharedstores
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.runs import recipients
from servers import make_test_server


@pytest.fixture
def server(tmp_path):
    return make_test_server(tmp_path)


def _routine(server, slug: str, *, enabled: bool = True, tags: tuple[str, ...] = (),
             roots: tuple = ()) -> None:
    d = server.routines_home / slug
    d.mkdir(parents=True, exist_ok=True)
    cfg = {"slug": slug, "enabled": enabled, "tags": list(tags),
           "fs_write_roots": [str(r) for r in roots]}
    (d / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    (d / "main.md").write_text("# recipe\n", encoding="utf-8")


def _carry(server, slug: str, tid: str, origin: str) -> None:
    """`slug` keeps the routine `origin` as its job `tid`."""
    job = jobs.new_job(tid, tid, "", by="operator")
    job["origin"] = origin
    doc = jobs.empty()
    doc["jobs"].append(job)
    jobs.save(server.routines_home / slug, doc)


@pytest.fixture
def merged(server):
    """`old` was switched off when `umbrella` took its work over as the job `old-work`. `peer`
    shares old's store, `cousin` two of its tags, `far` one; `retired-peer` would rank high by
    every measure but reads nothing itself.
    """
    store = sharedstores.stores_home(server.routines_home) / "grp-edu"
    store.mkdir(parents=True)
    _routine(server, "old", enabled=False, tags=("edu", "grant"), roots=(store,))
    _routine(server, "umbrella", tags=("edu",), roots=(store,))
    _routine(server, "peer", roots=(store,))
    _routine(server, "cousin", tags=("edu", "grant"))
    _routine(server, "far", tags=("grant",))
    _routine(server, "retired-peer", enabled=False, tags=("edu", "grant"), roots=(store,))
    _routine(server, "unrelated")
    _carry(server, "umbrella", "old-work", "old")
    return store


def test_the_routine_carrying_the_work_comes_first_and_names_the_job(server, merged):
    """Then the store before the tags, more shared tags before fewer, and nobody who reads
    nothing.
    """
    got = recipients.suggest(server, server.routines_home, "old")
    assert [s.slug for s in got] == ["umbrella", "peer", "cousin", "far"]
    first = got[0]
    assert first.job == "old-work"
    assert "carries 'old' as its job 'old-work'" in first.why
    assert got[1].why == "shares the store grp-edu"
    assert got[2].why == "shares the tags edu, grant"
    assert got[3].why == "shares the tag grant"


def test_the_sender_and_the_unrelated_are_never_offered(server, merged):
    """A run cannot address a report to itself."""
    got = [s.slug for s in recipients.suggest(server, server.routines_home, "old",
                                              exclude=("umbrella",))]
    assert "umbrella" not in got
    assert "unrelated" not in got and "retired-peer" not in got and "old" not in got


def test_lane_mates_rank_above_store_and_tag_sharers(server, merged):
    _routine(server, "next-in-line")
    lanes.create(server.routines_home, name="EDU",
                 members=[{"slug": "old"}, {"slug": "next-in-line"}])
    got = recipients.suggest(server, server.routines_home, "old")
    assert [s.slug for s in got][:2] == ["umbrella", "next-in-line"]
    assert "fires beside it in the lane 'EDU'" in got[1].why


def test_a_routine_whose_config_cannot_be_read_still_reads(server):
    """The registry stands in a switched-off config for a file it cannot load, and a report
    about that broken file is the one that must get through.
    """
    _routine(server, "broken")
    (server.routines_home / "broken" / "routine.yaml").write_text(": : not yaml : :\n",
                                                                  encoding="utf-8")
    assert "broken" in recipients.reader_slugs(server, server.routines_home)


def test_the_suggestions_read_as_one_sentence():
    text = recipients.render([{"slug": "umbrella", "why": "carries 'old' as its job 'old-work'",
                               "job": "old-work"},
                              {"slug": "peer", "why": "shares the store grp-edu"}])
    assert text.startswith("Routines that would read it: 'umbrella'")
    assert "address 'umbrella' and name the job 'old-work' in the title" in text
    assert "'peer' (shares the store grp-edu)" in text
    assert recipients.render([]).startswith("No routine that would read it")


# ---- a note in a shared store ----------------------------------------------------------------

def _write_note(server, sender: str, path) -> dict:
    ctx = run_context(server.routines_home / sender, "20261007-080000", server=server,
                      grants=GrantPolicy())
    return do_write_file({"kind": "write_file", "path": str(path),
                          "content": json.dumps({"from": sender, "text": "hi"})}, ctx)


def test_a_note_to_a_switched_off_sharer_is_refused_with_the_sharers_that_read(server, merged):
    """It starts no run, so it would never drain its notes. Only the store's own sharers are
    suggested, because a note reaches nobody else.
    """
    path = sharedstores.notes_dir(merged, "old") / "note-1.json"
    refusal = recipients.note_refusal(server, path)
    assert refusal is not None
    assert "'old' shares the store grp-edu but is disabled" in refusal
    assert "'umbrella'" in refusal and "'peer'" in refusal
    assert "'cousin'" not in refusal
    assert "name the job 'old-work' in the note" in refusal
    assert "addressed `report`" in refusal
    assert "but is disabled" in _write_note(server, "peer", path).get("error", "")
    assert not path.exists()


def test_a_note_reaches_a_sharer_that_reads_and_nobody_outside_the_store(server, merged):
    reads = sharedstores.notes_dir(merged, "umbrella") / "note-1.json"
    assert recipients.note_refusal(server, reads) is None
    outside = recipients.note_refusal(
        server, sharedstores.notes_dir(merged, "cousin") / "note-1.json")
    assert "does not share the store" in outside


def test_a_jobs_origin_that_is_no_slug_is_reported(server, merged):
    doc = jobs.load(server.routines_home / "umbrella")
    doc["jobs"][0]["origin"] = "Not A Slug"
    jobs.save(server.routines_home / "umbrella", doc)
    assert any("which is not a routine slug" in p
               for p in jobs.problems(server.routines_home / "umbrella"))
