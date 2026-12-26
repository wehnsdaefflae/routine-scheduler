"""The lane store: which routines fire together and when. A routine is in at most one lane, the
members keep the order they were given, and a file edited by hand degrades field by field instead
of taking the scheduler down.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
import yaml

from helpers import tmp_server
from lane_builders import m
from rsched.cli.validate import instance_notes
from rsched.core.paths import atomic_write_json
from rsched.fleet import lane_runs, lanes, sharedstores
from rsched.scheduling import firetimes


def _on_disk(home, *rows, **top):
    """The store as a hand edit left it."""
    atomic_write_json(lanes.lanes_file(home), {"lanes": list(rows), **top})
    return lanes.load(home)


def test_a_store_never_written_reads_as_the_default(tmp_path):
    assert lanes.load(tmp_path) == {"default_on_failure": "stop", "lanes": []}
    assert not lanes.lanes_file(tmp_path).exists()


def test_a_lane_keeps_its_members_in_order_each_once(tmp_path):
    rec = lanes.create(tmp_path, name="Morning",
                       members=[m("b"), m("a"), m("b"), m(""), m("c")])
    assert rec["members"] == [m("b"), m("a"), m("c")]
    assert lanes.member_slugs(rec) == ["b", "a", "c"]
    assert rec["id"].startswith("lane-")
    assert (rec["on_failure"], rec["paused"]) == (None, False)
    assert lanes.get(tmp_path, rec["id"]) == rec


@pytest.mark.parametrize("bad", [{"name": ""}, {"name": "   "}, {"on_failure": "explode"},
                                 {"cron": "not a cron"}, {"cron": "61 * * * *"}])
def test_a_value_a_lane_cannot_have_is_refused_at_both_doors(tmp_path, bad):
    with pytest.raises(ValueError, match=r"."):
        lanes.create(tmp_path, **{"name": "ok", **bad})
    assert lanes.list_lanes(tmp_path) == []
    rec = lanes.create(tmp_path, name="ok", cron="0 7 * * *", tz="UTC")
    with pytest.raises(ValueError, match=r"."):
        lanes.update(tmp_path, rec["id"], **bad)
    assert lanes.get(tmp_path, rec["id"]) == rec


def test_a_routine_is_in_at_most_one_lane(tmp_path):
    """In two scheduled lanes it would fire twice, which no ordering and no failure policy can
    undo, so the store refuses it and names exactly the slug already claimed."""
    morning = lanes.create(tmp_path, name="Morning", members=[m("a"), m("b")])
    with pytest.raises(ValueError, match=r"already claimed: b$"):
        lanes.create(tmp_path, name="Nightly", members=[m("b"), m("c")])
    assert [rec["name"] for rec in lanes.list_lanes(tmp_path)] == ["Morning"]
    nightly = lanes.create(tmp_path, name="Nightly", members=[m("c")])
    with pytest.raises(ValueError, match=r"already claimed: a$"):
        lanes.update(tmp_path, nightly["id"], members=[m("c"), m("a")])
    assert lanes.member_slugs(lanes.get(tmp_path, nightly["id"])) == ["c"]
    # an edit resubmits the members it keeps, which are the lane's own to keep
    lanes.update(tmp_path, morning["id"], members=[m("b"), m("a")])
    assert lanes.member_slugs(lanes.get(tmp_path, morning["id"])) == ["b", "a"]
    assert lanes.lane_of(tmp_path, "a")["id"] == morning["id"]


def test_a_routine_in_one_lane_may_share_any_number_of_stores(make_routine, tmp_path):
    """What routines read and write together is another question than when they fire: a store is
    named among each routine's own write roots, across lanes, and no lane claims it."""
    home = tmp_path / "routines"
    stores = [sharedstores.stores_home(home) / name for name in ("drafts", "facts", "figures")]
    roots = [str(store) for store in stores]
    for slug, lane in (("a", "Morning"), ("b", "Nightly")):
        cfg = make_routine(slug=slug) / "routine.yaml"
        cfg.write_text(yaml.safe_dump({**yaml.safe_load(cfg.read_text()),
                                       "fs_write_roots": roots}), encoding="utf-8")
        lanes.create(home, name=lane, members=[m(slug)])
    for store in stores:
        store.mkdir(parents=True)
    assert sorted(sharedstores.stores_of(home, roots)) == stores
    assert [sorted(sharedstores.sharers(home, store)) for store in stores] == [["a", "b"]] * 3
    assert [lanes.lane_of(home, slug)["name"] for slug in ("a", "b")] == ["Morning", "Nightly"]


def test_an_update_changes_only_what_it_names(tmp_path):
    """`on_failure=None` is a value of its own, "inherit the default", apart from leaving it out."""
    rec = lanes.create(tmp_path, name="G", on_failure="continue", cron="0 7 * * *", tz="UTC")

    def after(**change):
        lanes.update(tmp_path, rec["id"], **change)
        now = lanes.get(tmp_path, rec["id"])
        return now["name"], now["on_failure"], now["paused"]
    assert after(name="G2") == ("G2", "continue", False)
    assert after(on_failure=None) == ("G2", None, False)
    assert after(paused=True) == ("G2", None, True)
    assert after(on_failure="stop") == ("G2", "stop", True)
    assert after(paused=False) == ("G2", "stop", False)


def test_the_default_policy_outlives_any_lane(tmp_path):
    assert lanes.default_on_failure(tmp_path) == "stop"
    lanes.set_default_on_failure(tmp_path, "continue")
    rec = lanes.create(tmp_path, name="G")
    assert lanes.delete(tmp_path, rec["id"]) is True
    assert lanes.delete(tmp_path, rec["id"]) is False
    assert lanes.get(tmp_path, rec["id"]) is None
    assert lanes.default_on_failure(tmp_path) == "continue"


def test_deleting_a_lane_takes_its_arm_lock_and_leaves_its_chain(tmp_path):
    """A lock left behind counts lanes that no longer exist; a chain already in flight was
    promised its end."""
    rec = lanes.create(tmp_path, name="Gone", members=[m("a")], cron="0 7 * * *", tz="UTC")
    assert lane_runs.arm(tmp_path, rec, default_on_failure="stop") is not None
    lock = lanes.arm_lock_path(tmp_path, rec["id"])
    assert lock.exists()
    assert lanes.delete(tmp_path, rec["id"]) is True
    assert not lock.exists()
    assert lane_runs.read(tmp_path, rec["id"]) is not None


# ---- a store edited by hand -----------------------------------------------------------------


def test_a_corrupt_store_loses_only_what_is_corrupt(tmp_path):
    data = _on_disk(tmp_path, {"id": "lane-x", "name": "G", "on_failure": "bad",
                               "members": [{"slug": "a", "split": "yes"}, m("a"), "junk", 42]},
                    "junk", 42, default_on_failure="nonsense")
    assert data["default_on_failure"] == "stop"
    [lane] = data["lanes"]
    assert lane["members"] == [m("a")]
    assert lane["on_failure"] is None


@pytest.mark.parametrize(("field", "written", "read"), [
    ("cron", "junk junk", ""),
    ("tz", "Europe/Bavaria", ""),               # unknown: every reader then uses the server's
    ("tz", "Europe/Berlin ", "Europe/Berlin"),  # a stray space is repaired
    ("paused", "yes", True),
])
def test_one_bad_value_degrades_and_the_rest_of_the_row_survives(tmp_path, field, written, read):
    """An unknown zone would otherwise raise inside the scheduler's rescan at boot, before its
    loop exists: a daemon that answers and never fires another run."""
    row = {"id": "lane-x", "name": "G", "cron": "0 7 * * *", "tz": "UTC"}
    [lane] = _on_disk(tmp_path, {**row, field: written})["lanes"]
    assert {key: lane[key] for key in row} | {field: lane[field]} == {**row, field: read}


# ---- the lane's own schedule ----------------------------------------------------------------


def test_only_a_lane_with_a_cron_takes_over_its_members_schedules(tmp_path):
    rec = lanes.create(tmp_path, name="Sched", cron="0 7 * * *", tz="UTC")
    assert (rec["cron"], rec["tz"]) == ("0 7 * * *", "UTC")
    assert lanes.scheduled_member_slugs(tmp_path) == set()
    lanes.update(tmp_path, rec["id"], members=[m("alpha")])
    assert lanes.scheduled_member_slugs(tmp_path) == {"alpha"}
    lanes.update(tmp_path, rec["id"], cron="")
    assert lanes.scheduled_member_slugs(tmp_path) == set()


def test_a_paused_lane_has_no_next_fire_and_keeps_its_members(tmp_path):
    """One switch quiets the whole set: the members' own crons stay suppressed, and resuming
    gives the next future fire, never the ones the pause skipped."""
    rec = lanes.create(tmp_path, name="G", cron="0 7 * * *", tz="UTC", members=[m("a")])
    lanes.update(tmp_path, rec["id"], paused=True)
    now = datetime(2026, 8, 10, 8, 0, tzinfo=UTC)

    def next_fire():
        return firetimes.next_fire(lanes.schedulable(lanes.get(tmp_path, rec["id"])), now)
    assert next_fire() is None
    assert lanes.scheduled_member_slugs(tmp_path) == {"a"}
    lanes.update(tmp_path, rec["id"], paused=False)
    # in the lane's own zone: the pause is the subject, not what this machine's zone database holds
    assert next_fire() == datetime(2026, 8, 11, 7, 0, tzinfo=ZoneInfo("UTC"))


def test_validate_names_a_phantom_member_and_an_empty_scheduled_lane(make_routine, tmp_path):
    """No routine's own setup surface can see either, and nothing takes a deleted routine out of
    its lane."""
    make_routine(slug="alpha")
    server = tmp_server(tmp_path, create=False)
    lanes.create(server.routines_home, name="Labs", members=[m("alpha"), m("ghost")])
    lanes.create(server.routines_home, name="Empty", members=[], cron="0 7 * * *")
    lines = instance_notes(server)
    assert any("'ghost'" in ln and "not a routine" in ln for ln in lines)
    assert any("Empty" in ln and "no members" in ln for ln in lines)
    assert not any("alpha" in ln for ln in lines)
