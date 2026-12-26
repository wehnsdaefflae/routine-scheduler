"""A routine's own reminder store: it holds the tallies and what other routines set there, it never
stops a run from starting, and only its holder disposes of what it holds."""

from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest

from helpers import reminder, seed_local_reminders
from rsched.reminders import checks, dead, liveset, store
from scripted_run import TS


@pytest.fixture
def target(tmp_path):
    """The directory of a routine another one sets hooks on."""
    d = tmp_path / "routines" / "builder"
    (d / "state").mkdir(parents=True)
    return d


def test_local_round_trip_and_the_global_tally_share_one_file(tmp_path):
    local = [reminder(rid="rem-a", regex="^util:a"), reminder(rid="rem-b", regex="^util:b", did=2)]
    seed_local_reminders(tmp_path, local, {"rem-g": {**store.blank_stats(), "fires": 3}})
    back, gstats = store.load_local(tmp_path)
    assert [r.id for r in back] == ["rem-a", "rem-b"]
    assert back[1].stats["did"] == 2 and back[1].scope == "local"
    assert gstats["rem-g"]["fires"] == 3
    # a hand-broken file reads as an empty store instead of failing a run at boot
    store.local_path(tmp_path).write_text("{not json", encoding="utf-8")
    assert store.load_local(tmp_path) == ([], {})


@pytest.mark.parametrize("kind", [None, "nonsense"])
def test_a_record_naming_no_known_kind_reads_as_an_action_reminder(tmp_path, kind):
    """The store must not be able to break a run, so a missing or unknown kind is the default
    one rather than an exception while the run is being constructed."""
    row = {"id": "rem-x", "regex": "^util:danger", "description": "d", "created_run": "r:0",
           "stats": store.blank_stats()} | ({"kind": kind} if kind else {})
    path = store.local_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"reminders": [row]}), encoding="utf-8")
    assert [(r.kind, r.owner, r.foreign) for r in store.load_local(tmp_path)[0]] == [
        ("action", "", False)]


def test_a_kind_round_trips_through_the_local_store(tmp_path):
    seed_local_reminders(tmp_path, [reminder(rid="rem-r", regex="exit 2", kind="result")])
    loaded, _ = store.load_local(tmp_path)
    assert (loaded[0].kind, loaded[0].regex) == ("result", "exit 2")


def test_an_owner_round_trips_and_marks_the_hook_foreign(tmp_path):
    seed_local_reminders(tmp_path, [reminder(rid="rem-f", owner="watcher")])
    loaded, _ = store.load_local(tmp_path)
    assert (loaded[0].owner, loaded[0].foreign) == ("watcher", True)


@pytest.mark.parametrize("doc", [
    {"reminders": [{"id": "rem-1", "regex": "^util:x", "stats": {"fires": "many"}}]},
    {"reminders": [{"id": "rem-1", "regex": "^util:x", "stats": {"fires": [3]}}]},
    {"reminders": 5, "global_stats": {"rem-g": {"fires": 2}}},
    {"reminders": [], "global_stats": ["rem-g"]},
])
def test_a_hand_broken_store_never_stops_a_run_from_starting(tmp_path, doc):
    """The store is read while the run is being constructed, so an unparseable field reads
    as nothing rather than raising."""
    store.local_path(tmp_path).parent.mkdir(parents=True)
    store.local_path(tmp_path).write_text(json.dumps(doc), encoding="utf-8")
    local, gstats = store.load_local(tmp_path)
    assert all(isinstance(n, int) for r in local for n in r.stats.values())
    assert all(isinstance(n, int) for s in gstats.values() for n in s.values())


def test_load_local_stays_the_stores_reader(tmp_path, monkeypatch):
    """`load_local` never serves the stream: `record`, `dispose` and `set_for` work off it,
    and a mutator reading its own projection would write served definitions back."""
    rd = tmp_path / "r"
    store.save_local(rd, [reminder("rem-1", "^stored:")], {})
    monkeypatch.setattr(liveset, "definitions",
                        lambda home, routine: {"rem-9": reminder("rem-9", "^streamed:").as_record()})
    live, _g = store.load_local(rd)
    assert [r.id for r in live] == ["rem-1"] and live[0].regex == "^stored:"


def test_record_bumps_the_tally_for_both_scopes_in_the_local_file(tmp_path):
    local = reminder(rid="rem-l", regex="^util:a")
    seed_local_reminders(tmp_path, [local])
    # the tally AFTER the increment comes back, so a frozen in-memory copy can be refreshed
    assert store.record(tmp_path, local, "fires")["fires"] == 1
    assert store.record(tmp_path, local, "would_have")["would_have"] == 1
    store.record(tmp_path, reminder(rid="rem-g", scope="global"), "could_not")
    back, gstats = store.load_local(tmp_path)
    assert back[0].stats["fires"] == 1 and back[0].stats["would_have"] == 1
    assert gstats["rem-g"]["could_not"] == 1
    store.record(tmp_path, local, "nonsense")          # not a stat field: ignored, never raises
    assert store.load_local(tmp_path)[0][0].stats["fires"] == 1


def test_a_pattern_that_stopped_compiling_never_fires_rather_than_raising():
    """A hand-edited file with a broken pattern is inert, not an exception on every action."""
    assert reminder(regex="^util:(").matches("util:anything") is False


def test_a_catastrophic_pattern_is_cut_off_and_does_not_fire():
    """Every action passes the hold check, so a pattern that backtracks without end is
    stopped at `MATCH_TIMEOUT_S` of processor time and reads as not firing."""
    slow = reminder(regex=r"(a|aa)+$")
    started = time.process_time()
    assert slow.matches("a" * 60 + "!") is False
    spent = time.process_time() - started
    assert store.MATCH_TIMEOUT_S * 0.9 < spent < store.MATCH_TIMEOUT_S * 10


def test_a_long_action_leaves_an_ordinary_pattern_far_from_the_cut_off():
    """The cut-off ends runaways only: a wide pattern over the longest target takes a fraction."""
    started = time.process_time()
    reminder(regex=r"^shell: .*\brm\b.*-rf").matches("shell: " + "x y/" * store.MATCH_TARGET_CHARS)
    assert time.process_time() - started < store.MATCH_TIMEOUT_S / 2


def test_a_pattern_is_searched_in_the_actions_rendering():
    assert checks.regex_problem("^util:fs-ops mv ") is None
    assert reminder(regex="^util:fs-ops mv ").matches("util:fs-ops mv a b")
    assert not reminder(regex="^util:fs-ops mv ").matches("util:fs-ops cp a b")


def test_matching_selects_by_kind():
    live = [reminder(rid="rem-a", regex="danger", kind="action"),
            reminder(rid="rem-r", regex="danger", kind="result")]
    assert [r.id for r in store.matching(live, "util:danger")] == ["rem-a"]
    assert [r.id for r in store.matching(live, "util:danger", kind="result")] == ["rem-r"]


@pytest.mark.parametrize(("stats", "expected"), [
    ({"fires": 4, "could_not": 4}, False),                      # too few fires to be evidence
    ({"fires": 6, "could_not": 4, "would_have": 1, "didnt": 1}, True),
    ({"fires": 6, "could_not": 2, "would_have": 3, "didnt": 1}, False),   # it is working
    ({"fires": 6, "could_not": 3, "would_have": 3}, False),      # a tie is not a plurality
    ({"fires": 9}, False),                                       # unlabelled says nothing
])
def test_looks_too_broad_reads_could_not_as_the_indicting_label(stats, expected):
    """`could_not` is the one label that indicts the pattern: the consequence was impossible
    for the held action, so the turn bought nothing. `would_have` and `didnt` describe a
    reminder doing its job."""
    assert store.looks_too_broad({**store.blank_stats(), **stats}) is expected


def test_set_for_writes_into_the_targets_own_store_and_stamps_the_owner(target):
    """A hook set on another routine lands in that routine's own file, naming who set it."""
    added = store.set_for(target, regex="^shell: git push", description="it publishes at once",
                          kind="action", owner="watcher", run_ts="20261001-120000")
    loaded, _ = store.load_local(target)
    assert [r.id for r in loaded] == [added.id]
    assert (loaded[0].owner, loaded[0].foreign) == ("watcher", True)
    assert loaded[0].regex == "^shell: git push"


def test_set_for_refuses_to_exceed_the_targets_cap(target):
    """The cap is a backstop on the target's turns, so a foreign writer obeys it too."""
    seed_local_reminders(target, [reminder(rid=f"rem-{n}", regex=f"^util:x{n}")
                                  for n in range(store.MAX_LOCAL)])
    with pytest.raises(store.ReminderCapError):
        store.set_for(target, regex="^util:one-too-many", description="d", kind="action",
                      owner="watcher", run_ts="20261001-120000")


def test_set_for_will_not_duplicate_a_live_pattern_of_the_same_kind(target):
    store.set_for(target, regex="^shell: git push", description="d", kind="action",
                  owner="watcher", run_ts="20261001-120000")
    with pytest.raises(store.ReminderDuplicateError):
        store.set_for(target, regex="^shell: git push", description="again", kind="action",
                      owner="watcher", run_ts="20261001-120001")
    # the same pattern on a DIFFERENT kind is a different consequence class and is allowed
    second = store.set_for(target, regex="^shell: git push", description="the result of it",
                           kind="result", owner="watcher", run_ts="20261001-120001")
    assert second.kind == "result"


@pytest.mark.parametrize("disposition", list(store.DISPOSITIONS))
def test_every_disposition_round_trips_in_the_targets_own_store(tmp_path, disposition):
    seed_local_reminders(tmp_path, [reminder(rid="rem-f", owner="watcher")])
    store.dispose(tmp_path, "rem-f", disposition)
    loaded, _ = store.load_local(tmp_path)
    if disposition == "remove":
        assert loaded == []
        return
    assert loaded[0].disposition == disposition


def test_an_owner_cannot_set_again_what_the_target_removed(target):
    """The removal is remembered in the target's store, for that owner and pattern only: the
    owner may still set a different one."""
    added = store.set_for(target, regex="^shell: git push", description="d", kind="action",
                          owner="watcher", run_ts="20261001-120000")
    store.dispose(target, added.id, "remove")
    raw = json.loads(store.local_path(target).read_text(encoding="utf-8"))
    assert raw["refused"] == [{"owner": "watcher", "regex": "^shell: git push",
                               "kind": "action"}]
    with pytest.raises(store.ReminderRefusedError):
        store.set_for(target, regex="^shell: git push", description="d", kind="action",
                      owner="watcher", run_ts="20261001-160000")
    # …and the refusal is about THIS pattern only: the owner may still set a different one
    other = store.set_for(target, regex="^shell: git tag", description="d", kind="action",
                          owner="watcher", run_ts="20261001-160000")
    assert other.regex == "^shell: git tag"


def test_a_retired_id_is_never_allocated_again(make_routine):
    """A retired row leaves the live set while its annotation stays keyed to its id, so an
    allocator reserving only the live ids would hand a new caution a death marker. A muted
    row's id stays reserved too."""
    d = make_routine(slug="reuse")
    (d / "state").mkdir(exist_ok=True)
    retired = reminder(f"rem-{TS}-1", regex="^script:review_reduce")
    store.save_local(d, [retired], {})
    dead.annotate(d, retired.id, by="reuse", reason="the predicate was fixed",
                  at="2026-11-17T07:29:29+01:00")

    live = dead.live(d, store.load_local(d)[0])
    assert live == [], "the dead filter did not remove the retired row"
    # the live set alone would give the id away
    assert store.new_id(TS, {r.id for r in live}) == retired.id

    reserved = store.reserved_ids(d, {r.id for r in live})
    assert retired.id in reserved
    fresh = store.new_id(TS, reserved)
    assert fresh != retired.id
    assert fresh == f"rem-{TS}-2"

    # …and a row that is only MUTED keeps its id reserved too: its definition is still there
    muted = replace(reminder(f"rem-{TS}-2", "^util:muted"), disposition="mute", muted_run="r:9")
    store.save_local(d, [muted], {})
    assert muted.id in store.reserved_ids(d, set())


def test_reserving_ids_survives_a_store_it_cannot_read(make_routine):
    """Ids are reserved while a run is being constructed, so an unreadable store reserves
    what it could read instead of raising."""
    d = make_routine(slug="broken")
    (d / "state").mkdir(exist_ok=True)
    (d / "state" / "reminders.json").write_text("{not json at all")

    assert store.reserved_ids(d, {"rem-x-1"}) == {"rem-x-1"}
    assert store.reserved_ids(d, set()) == set()
