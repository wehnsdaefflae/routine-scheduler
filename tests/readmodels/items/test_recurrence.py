"""A closed item came back when the change that closed it is measured and its signature is still there, or
worse; a measurement says so and never an item's prose."""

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


def _home(tmp_path, before, after, *, items=("F7",), runs=2):
    """A routine with two runs before a change and two after it, and the change's contract, which wants
    `runs` of them to be measured."""
    home = tmp_path / "routines"
    (home / SLUG).mkdir(parents=True)
    (home / SLUG / "routine.yaml").write_text(f"slug: {SLUG}\n", encoding="utf-8")
    write_usage_stream(home, [
        measured_run(1, slug=SLUG, frictions=before), measured_run(2, slug=SLUG, frictions=before),
        measured_run(3, slug=SLUG, recipe="c2", frictions=after),
        measured_run(4, slug=SLUG, recipe="c2", frictions=after)])
    contract = {"ts": "2026-10-02T12:00:00+02:00", "change": "c0ffee", "component": "recipe",
                "targets": ["friction:edit_miss"], "direction": "down", "runs": runs,
                "rollback": "dec0de", **({"items": list(items)} if items else {})}
    path = contract_record.contract_path(home / SLUG)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(contract) + "\n", encoding="utf-8")
    memo.reset()
    return home


def _applied(home, status: str) -> dict:
    items = {i: {"id": i, "status": status} for i in ("F7", "F8")}
    recurrence.apply(items, home)
    assert items["F8"] == {"id": "F8", "status": status}      # no contract names it
    return items["F7"]


@pytest.mark.parametrize(("before", "after"), [({"edit_miss": 2}, {"edit_miss": 1}),
                                               ({}, {"edit_miss": 1})])
def test_a_closed_item_whose_signature_is_still_there_came_back(tmp_path, before, after):
    """Or is there for the first time. The change and what it was measured by stand beside it."""
    item = _applied(_home(tmp_path, before, after), "addressed")
    assert item["status"] == "recurred"
    assert (item["recurred"]["change"], item["recurred"]["targets"]) == (
        "c0ffee", ["friction:edit_miss"])


@pytest.mark.parametrize(("before", "after", "runs", "status"), [
    pytest.param({"edit_miss": 2}, {}, 2, "addressed", id="the-fix-held"),
    pytest.param({}, {}, 2, "addressed", id="it-never-occurred"),
    pytest.param({"edit_miss": 2}, {"edit_miss": 1}, 5, "addressed", id="too-few-runs-to-say"),
    pytest.param({"edit_miss": 2}, {"edit_miss": 1}, 2, "in_progress", id="it-is-still-worked-on"),
    pytest.param({"edit_miss": 2}, {"edit_miss": 1}, 2, "dropped", id="it-was-never-fixed")])
def test_an_item_that_did_not_come_back_keeps_its_status(tmp_path, before, after, runs, status):
    """Nothing is written on it."""
    assert _applied(_home(tmp_path, before, after, runs=runs), status) == {
        "id": "F7", "status": status}


def test_the_index_watches_the_measurements_only_when_a_contract_names_an_item(tmp_path):
    """The contract and both streams its score reads; they move with every run, and the index would be
    rebuilt for nothing."""
    assert recurrence.source_paths(_home(tmp_path / "a", {}, {}, items=())) == []
    home = _home(tmp_path / "b", {}, {})
    assert set(recurrence.source_paths(home)) == {contract_record.contract_path(home / SLUG),
                                                  usage_stream.stream_path(home),
                                                  stream.stream_path(home)}
