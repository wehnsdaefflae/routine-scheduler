"""A closed item whose fix's own change contract reads its signature still present, or moved
the wrong way, is `recurred` (D262, readmodels/items/recurrence.py); a confirmed fix, an
unmeasured one, and a signature that never occurred on either side are not."""

from __future__ import annotations

import json

import pytest

from helpers import measured_run, write_usage_stream
from rsched.core import memo
from rsched.health import stream
from rsched.measures.changes import contract_record
from rsched.readmodels.items import recurrence
from rsched.runs import usage_stream

SLUG = "doer"
MIDNIGHT = "2026-10-02T12:00:00+02:00"      # after run 2, before run 3


def _home(tmp_path, before, after, *, items=("F7",), runs=2):
    home = tmp_path / "routines"
    (home / SLUG).mkdir(parents=True)
    (home / SLUG / "routine.yaml").write_text(f"slug: {SLUG}\n", encoding="utf-8")
    write_usage_stream(home, [
        measured_run(1, slug=SLUG, frictions=before), measured_run(2, slug=SLUG, frictions=before),
        measured_run(3, slug=SLUG, recipe="c2", frictions=after),
        measured_run(4, slug=SLUG, recipe="c2", frictions=after)])
    record = {"ts": MIDNIGHT, "change": "c0ffee", "component": "recipe",
              "targets": ["friction:edit_miss"], "direction": "down", "runs": runs,
              "rollback": "dec0de", **({"items": list(items)} if items else {})}
    path = contract_record.contract_path(home / SLUG)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    memo.reset()
    return home


@pytest.mark.parametrize(("before", "after", "back"), [
    ({"edit_miss": 2}, {"edit_miss": 1}, True),      # no_effect, still present
    ({}, {"edit_miss": 1}, True),                     # regressed
    ({"edit_miss": 2}, {}, False),                    # confirmed
    ({}, {}, False),                                  # never occurred on either side
])
def test_a_closed_item_recurs_only_when_its_contract_reads_the_signature_back(
        tmp_path, before, after, back):
    home = _home(tmp_path, before, after)
    items = {"F7": {"id": "F7", "status": "addressed"}, "F8": {"id": "F8", "status": "addressed"}}
    recurrence.apply(items, home)
    assert (items["F7"]["status"] == "recurred") is back
    assert items["F8"]["status"] == "addressed"
    if back:
        assert items["F7"]["recurred"]["change"] == "c0ffee"
        assert items["F7"]["recurred"]["targets"] == ["friction:edit_miss"]


def test_an_unmeasured_contract_or_a_live_item_is_left_alone(tmp_path):
    home = _home(tmp_path, {"edit_miss": 2}, {"edit_miss": 1}, runs=5)     # underexposed
    items = {"F7": {"id": "F7", "status": "addressed"}}
    recurrence.apply(items, home)
    assert items["F7"]["status"] == "addressed"
    home2 = _home(tmp_path / "b", {"edit_miss": 2}, {"edit_miss": 1})
    live = {"F7": {"id": "F7", "status": "in_progress"}}
    recurrence.apply(live, home2)
    assert live["F7"]["status"] == "in_progress"


def test_the_index_fingerprint_gains_the_contracts_only_when_one_names_an_item(tmp_path):
    assert recurrence.source_paths(_home(tmp_path / "a", {}, {}, items=())) == []
    home = _home(tmp_path / "b", {}, {})
    paths = recurrence.source_paths(home)
    # the contract, and both streams its score reads: a `health:` target moves on the second
    assert set(paths) == {contract_record.contract_path(home / SLUG),
                          usage_stream.stream_path(home), stream.stream_path(home)}


def test_a_contract_names_items_only_as_ledger_ids(tmp_path):
    row = contract_record.write_contract(tmp_path, change="c", component="recipe",
                                         targets=["friction:edit_miss"], direction="down",
                                         runs=3, rollback="b", items=["F12", "D3"])
    assert row["items"] == ["F12", "D3"]
    with pytest.raises(ValueError, match="ledger ids"):
        contract_record.write_contract(tmp_path, change="c", component="recipe",
                                       targets=["friction:edit_miss"], direction="down",
                                       runs=3, rollback="b", items=["finding 12"])
