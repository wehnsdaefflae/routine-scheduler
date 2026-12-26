"""The reminders a run holds: definitions from the hook stream alone, tallies from the store, a
local pattern over the library's, and only the curated ones that reach the routine."""

from __future__ import annotations

import json
from dataclasses import replace

from helpers import reminder, seed_local_reminders
from reminder_builders import record_on_stream
from rsched.config import ServerConfig
from rsched.measures import health_cautions
from rsched.reminders import curated, liveset, store


def _stream(monkeypatch, *rows):
    """Make the hook stream define exactly `rows`."""
    monkeypatch.setattr(liveset, "definitions",
                        lambda home, routine: {r.id: r.as_record() for r in rows})


def test_a_stream_served_definition_keeps_the_stores_tally(tmp_path, monkeypatch):
    """The definition is the stream's and the tally the store's: a tally is the routine's own
    evidence about a pattern, and the stream carries no counter."""
    store.save_local(tmp_path, [reminder("rem-1", "^util:", fires=7, would_have=2, did=3)],
                     {"rem-g": {**store.blank_stats(), "fires": 4, "would_have": 2}})
    _stream(monkeypatch, reminder("rem-1", "^shell:"), reminder("rem-2", "^script:"))
    live, gstats = liveset.read_local(tmp_path, tmp_path)
    assert {r.id: r.regex for r in live} == {"rem-1": "^shell:", "rem-2": "^script:"}
    tally = next(r.stats for r in live if r.id == "rem-1")
    assert (tally["fires"], tally["would_have"], tally["did"]) == (7, 2, 3)
    assert (gstats["rem-g"]["fires"], gstats["rem-g"]["would_have"]) == (4, 2)


def test_what_the_stream_does_not_define_for_the_routine_is_not_served(tmp_path, monkeypatch):
    """A row only the store holds is not in the live set, and neither is a curated definition:
    that store is the library's."""
    store.save_local(tmp_path, [reminder("rem-1"), reminder("rem-stored", "^util:x")], {})
    _stream(monkeypatch, reminder("rem-1"), reminder("rem-g", "^util:y", scope="global"))
    assert [r.id for r in liveset.read_local(tmp_path, tmp_path)[0]] == ["rem-1"]


def test_a_broken_store_still_serves_the_streams_definitions(tmp_path, monkeypatch):
    """This read happens while a run is being constructed, where a raise means the run never
    starts."""
    store.local_path(tmp_path).parent.mkdir()
    store.local_path(tmp_path).write_text("{not json", encoding="utf-8")
    _stream(monkeypatch, reminder("rem-1"))
    live, gstats = liveset.read_local(tmp_path, tmp_path)
    assert [r.id for r in live] == ["rem-1"] and gstats == {}


def test_a_stream_only_reminder_gains_a_store_row_so_its_writers_reach_it(tmp_path, monkeypatch):
    """`record` and `dispose` work off the store and do nothing for an id it lacks, so a
    definition only the stream holds is given a row, with an empty tally, exactly once."""
    store.save_local(tmp_path, [], {})
    only = reminder("rem-only-1", "^shell: rm -rf", "it removes a tree")
    _stream(monkeypatch, only)
    assert store.record(tmp_path, only, "fires")["fires"] == 0
    assert store.dispose(tmp_path, only.id, "mute", "r:2") == ""

    assert liveset.materialize_stream_only(tmp_path, tmp_path) == [only.id]

    [row] = store.load_local(tmp_path)[0]
    assert (row.regex, row.description, row.stats["fires"]) == (
        "^shell: rm -rf", "it removes a tree", 0)
    assert store.record(tmp_path, row, "fires")["fires"] == 1
    assert store.dispose(tmp_path, only.id, "mute", "r:2") == "mute"
    assert liveset.materialize_stream_only(tmp_path, tmp_path) == []


def test_materializing_touches_neither_a_stored_row_nor_a_curated_definition(
        tmp_path, monkeypatch):
    """It fills a gap: a row on disk keeps its tally, and a curated definition is never copied
    into a routine's private file, where no curation would reach it."""
    held = reminder("rem-held", "^util:held", fires=9, could_not=1, would_have=2)
    store.save_local(tmp_path, [held], {})
    _stream(monkeypatch, held, reminder("rem-lib", "^shell: curl", scope="global"))
    assert liveset.materialize_stream_only(tmp_path, tmp_path) == []
    assert store.load_local(tmp_path)[0] == [held]


def test_the_union_is_local_over_global_by_regex(tmp_path):
    """The same pattern is the same consequence class, so the routine's own shadows the
    library's; the `reminders` dial decides whether the layer is read at all and governs
    authoring beyond that."""
    lib = tmp_path / "library" / "reminders"
    curated.write_global(lib, reminder(rid="rem-g1", regex="^util:a", desc="the library's take",
                                       scope="global"))
    curated.write_global(lib, reminder(rid="rem-g2", regex="^util:z", desc="only global",
                                       scope="global"))
    seed_local_reminders(tmp_path, [reminder(rid="rem-l", regex="^util:a", desc="mine wins")])

    assert liveset.active(tmp_path, lib, "none") == []
    # the curated set reaches a routine at `local`: the dial governs authoring, not reading
    union = liveset.active(tmp_path, lib, "local")
    # same regex = the same match class, so the local one shadows the library's; a different
    # regex is a different class and both stay live
    assert [r.id for r in union] == ["rem-l", "rem-g2"]
    assert union[0].description == "mine wins"
    assert [r.id for r in liveset.active(tmp_path, lib, "global")] == ["rem-l", "rem-g2"]
    # the library copy carries the definition only — the evidence about it is per-routine
    rec = json.loads((lib / "rem-g1.json").read_text(encoding="utf-8"))
    assert set(rec) == {"id", "regex", "description", "reach", "kind", "created_run"}


def test_one_pattern_on_two_kinds_is_two_consequence_classes(tmp_path):
    seed_local_reminders(tmp_path, [reminder(rid="rem-l", regex="^util:danger", kind="result")])
    home = tmp_path / "lib" / "reminders"
    home.mkdir(parents=True)
    curated.write_global(home, reminder(rid="rem-g", regex="^util:danger", kind="action",
                                    scope="global", reach="universal"))
    live = liveset.active(tmp_path, home, "local")
    assert sorted(r.id for r in live) == ["rem-g", "rem-l"]


def test_a_listed_reminder_reaches_only_the_routines_that_list_it(tmp_path):
    lib = tmp_path / "library" / "reminders"
    curated.write_global(lib, reminder(rid="rem-git", regex="^shell: git push", scope="global",
                                       reach="listed"))
    curated.write_global(lib, reminder(rid="rem-any", regex="^util:x", scope="global"))
    assert [r.id for r in liveset.active(tmp_path, lib, "local")] == ["rem-any"]
    assert [r.id for r in liveset.active(tmp_path, lib, "local", listed=["rem-git"])] == [
        "rem-any", "rem-git"]


def test_a_mute_lasts_the_run_that_made_it_and_keeps_the_definition(tmp_path):
    """`mute` means "not this run": the hook leaves that run's live set, its definition stays
    for its owner to see, and the next run is held again."""
    muting, later = "builder:20261018-130004", "builder:20261019-030004"
    held = reminder("rem-f", owner="watcher")
    seed_local_reminders(tmp_path, [held])
    store.dispose(tmp_path, "rem-f", "mute", run_id=muting)
    record_on_stream(tmp_path.parent, held, by=tmp_path.name, target=tmp_path.name,
                     disposition="mute")
    home = tmp_path / "lib" / "reminders"
    assert liveset.active(tmp_path, home, "local", run_id=muting) == []
    assert [r.id for r in liveset.active(tmp_path, home, "local", run_id=later)] == ["rem-f"]
    [row] = store.load_local(tmp_path)[0]
    assert (row.disposition, row.muted_run) == ("mute", muting)


def test_a_mute_with_no_stamp_has_expired(tmp_path):
    """A mute that names no run would be a permanent silence nobody decided."""
    seed_local_reminders(tmp_path, [replace(reminder("rem-old", owner="watcher"),
                                            disposition="mute", muted_run="")])
    assert [r.id for r in liveset.active(tmp_path, tmp_path / "lib" / "reminders", "local",
                                         run_id="builder:20261019-030004")] == ["rem-old"]


def test_keeping_a_hook_muted_earlier_in_the_same_run_makes_it_live_again(tmp_path):
    """The holder's last word in the run counts."""
    run = "builder:20261018-130004"
    held = reminder("rem-f", owner="watcher")
    seed_local_reminders(tmp_path, [held])
    for word in ("mute", "keep"):
        store.dispose(tmp_path, "rem-f", word, run_id=run)
        record_on_stream(tmp_path.parent, held, by=tmp_path.name, target=tmp_path.name,
                         disposition=word)
    [row] = store.load_local(tmp_path)[0]
    assert (row.disposition, row.muted_run) == ("keep", "")
    assert [r.id for r in liveset.active(tmp_path, tmp_path / "lib" / "reminders", "local",
                                         run_id=run)] == ["rem-f"]


def test_a_holders_disposition_does_not_take_over_a_foreign_hooks_ownership(tmp_path):
    """The owner decides who may remove a hook, so the holder's say about it is a disposition
    and never a transfer of title."""
    foreign = reminder("rem-7", "^util:send", "it speaks as him to a real person")
    record_on_stream(tmp_path, foreign, by="sibling", target="holder")
    assert liveset.definitions(tmp_path, routine="holder")["rem-7"]["owner"] == "sibling"

    record_on_stream(tmp_path, foreign, by="holder", target="holder", disposition="mute")

    after = liveset.definitions(tmp_path, routine="holder")["rem-7"]
    assert (after["disposition"], after["owner"]) == ("mute", "sibling")


def test_the_health_view_serves_the_streams_definition_with_the_stored_tally(make_routine):
    """The Health tab reads the same two halves a run does, so it never shows a pattern the run
    would not be held by."""
    d = make_routine(slug="served")
    stored = reminder("rem-5", "^util:OLD", "the stored wording", fires=7, would_have=2)
    store.save_local(d, [stored], {})
    record_on_stream(d.parent, replace(stored, regex="^util:CURRENT",
                                       description="the stream's wording"), by="served")

    payload = health_cautions.cautions(ServerConfig(routines_home=d.parent), d)

    [row] = [r for r in payload["reminders"] if r["id"] == "rem-5"]
    assert (row["regex"], row["description"]) == ("^util:CURRENT", "the stream's wording")
    assert (row["stats"]["fires"], row["stats"]["would_have"]) == (7, 2)
