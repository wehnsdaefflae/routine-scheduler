"""The spool: one file per queued entry, read back in the order it was written, with the fire
ledger of its family beside it."""

from pathlib import Path

import pytest

from rsched.core import spool


def test_same_second_burst_sorts_in_write_order(tmp_path: Path):
    """The nanosecond sample in the name orders a burst inside one second (F298)."""
    written = [spool.write(tmp_path, "pending-edits", "r", {"n": i}, prefix="pe")
               for i in range(12)]
    assert spool.pending(tmp_path, "pending-edits", "r", "pe") == written


def test_write_takes_exactly_one_of_prefix_and_name(tmp_path: Path):
    with pytest.raises(ValueError):
        spool.write(tmp_path, "triggers", "r", {}, prefix="evt", name="evt-x.json")
    with pytest.raises(ValueError):
        spool.write(tmp_path, "triggers", "r", {})


def test_id_addressed_write_uses_the_verbatim_name(tmp_path: Path):
    p = spool.write(tmp_path, "schedule-once", "r", {"id": "so-1"}, name="req-so-1.json")
    assert p.name == "req-so-1.json"
    assert spool.pending(tmp_path, "schedule-once", "r", "req") == [p]


def test_pending_filters_by_prefix_and_survives_missing_dir(tmp_path: Path):
    assert spool.pending(tmp_path, "triggers", "nope", "evt") == []
    spool.write(tmp_path, "triggers", "r", {}, prefix="evt")
    (spool.spool_dir(tmp_path, "triggers", "r") / "state.json").write_text("{}")
    assert len(spool.pending(tmp_path, "triggers", "r", "evt")) == 1


def test_slugs_with_names_only_the_slugs_that_have_an_entry_waiting(tmp_path: Path):
    assert spool.slugs_with(tmp_path, "triggers", "evt") == []
    for slug in ("b", "a"):
        spool.write(tmp_path, "triggers", slug, {}, prefix="evt")
    spool.write_state(tmp_path, "triggers", "ledger-only", {"fired": 1})
    assert spool.slugs_with(tmp_path, "triggers", "evt") == ["a", "b"]


def test_a_broken_fire_ledger_reads_as_nothing_fired(tmp_path: Path):
    spool.write_state(tmp_path, "triggers", "r", {"fired": 1})
    assert spool.read_state(tmp_path, "triggers", "r") == {"fired": 1}
    (spool.spool_dir(tmp_path, "triggers", "r") / "state.json").write_text("[1", encoding="utf-8")
    assert spool.read_state(tmp_path, "triggers", "r") == {}


def test_dropped_entries_are_gone_and_the_log_says_why(tmp_path: Path, caplog):
    gone = spool.write(tmp_path, "triggers", "r", {}, prefix="evt")
    spool.drop([gone, gone], what="trigger events", slug="r", reason="the routine is off")
    assert not gone.exists()
    assert "trigger events dropped routine=r" in caplog.text
    assert "the routine is off" in caplog.text
