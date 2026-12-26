"""A finding or a decision is a hook, and its record is read back out of it: what a record holds goes
through the stream and returns unchanged, whatever shape self-audit wrote it in."""

from __future__ import annotations

import json

import pytest

from rsched.hooks.model import SOURCES, from_record
from rsched.items.records import SOURCE, hook_of_record, record_of, seed_hooks

#: Evidence as a list and as a bare string, a proof map, a null, an id whose own case differs from
#: the key it is stored under, and a row that has left the report.
RECORDS: dict[str, dict] = {
    "F994": {"kind": "finding",
             "entry": {"id": "F994", "severity": "problem", "status": "addressed",
                       "owner": "self-audit", "title": "t", "detail": "d",
                       "evidence": ["one", "two"]},
             "report": {"run_id": "self-audit:1",
                        "generated": "2026-12-03T02:04:41+01:00",
                        "since": {"commit": "059e5a83"}},
             "seen": "2026-12-03T02:04:41+01:00", "left": ""},
    "F557B": {"kind": "finding",
              "entry": {"id": "F557b", "status": "settled", "title": "t", "detail": "d",
                        "evidence": "a bare string",
                        "refs": "R1", "origin": "prose"},
              "report": {"run_id": "self-audit:1", "generated": "g", "since": {}},
              "seen": "2026-11-30T01:00:00+01:00", "left": "2026-12-01T01:00:00+01:00"},
    "D328": {"kind": "decision",
             "entry": {"id": "D328", "title": "t", "detail": "d", "options": ["a", "b"],
                       "status": "in_progress", "owner": "scheduler-builder",
                       "proof": {"predicate": "p", "reads": "r"}, "handed": None,
                       "addressed": ["0.656.0"]},
             "report": {"run_id": "self-audit:2", "generated": "g", "since": {"commit": "c"}},
             "seen": "2026-12-03T02:04:41+01:00", "left": ""},
}


@pytest.mark.parametrize("item_id", sorted(RECORDS))
def test_a_record_comes_back_from_its_hook_unchanged(item_id):
    """From the hook in memory, and from the JSON the stream really holds; the id keeps the case it is
    stored under."""
    record = RECORDS[item_id]
    hook = hook_of_record(item_id, record)
    stored = from_record(json.loads(json.dumps(hook.as_record())))
    assert (record_of(hook), record_of(stored), stored.id) == (record, record, item_id)


def test_the_source_of_an_item_hook_is_a_known_one():
    """A row of an unknown source is refused by every reader of the stream."""
    assert SOURCE in SOURCES


@pytest.mark.parametrize(("owner", "expected"), [
    ("scheduler-builder", "routine:scheduler-builder"),
    ("operator", "operator"),
    ("", "triage"),
])
def test_an_item_is_addressed_to_whoever_owns_it(owner, expected):
    """So one reader folds findings, decisions and reports by whom they concern; what nobody owns is
    triage's."""
    entry = {"id": "F1", "status": "open", "title": "t", "detail": "d"}
    if owner:
        entry["owner"] = owner
    hook = hook_of_record("F1", {"kind": "finding", "entry": entry, "report": {}, "seen": "t",
                                 "left": ""})
    assert hook.addressee == expected


def test_a_live_row_is_open_on_the_stream_and_a_closed_one_settled():
    """A reader of the stream can tell what is owed without knowing self-audit's status words."""
    def disposition(status: str) -> str:
        return hook_of_record("F1", {"kind": "finding", "entry": {"status": status},
                                     "report": {}, "seen": "t", "left": ""}).disposition

    assert [disposition(s) for s in ("open", "in_progress")] == ["open", "open"]
    assert [disposition(s) for s in ("addressed", "settled", "dropped", "")] == ["settled"] * 4


def test_old_records_enter_the_stream_oldest_first():
    """In a file that is only appended to, the later row is the later fact."""
    hooks = seed_hooks(RECORDS)
    assert [h.id for h in hooks] == ["F557B", "F994", "D328"]
    assert [h.ts for h in hooks] == sorted(h.ts for h in hooks)
