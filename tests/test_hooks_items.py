"""A finding or decision is a HOOK, and the item record store is its projection (F945 step 2). The hook is written first and `item-records.json` is folded from the stream, so the round trip `record_of(hook_of_record(id, record)) == record` is the contract between the two halves — pinned per record shape the live store holds, because a projection built against the shape a WRITER emits rather than the shape the FILE holds round-trips wrongly."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.hooks import store as hookstore
from rsched.hooks.model import SOURCES, from_record
from rsched.items import records
from rsched.items.records import SOURCE, hook_of_record, rebuild, record_of, seed_hooks

#: One record per shape the live store holds, measured over all 1,308 of them: `evidence` as a
#: list and as a bare string, `proof` as a dict, `handed` as None, `addressed` as a list, an id
#: with a lowercase suffix (F557b — so nothing may normalize case), and a DEPARTED row.
RECORDS: dict[str, dict] = {
    "F994": {"kind": "finding",
             "entry": {"id": "F994", "severity": "problem", "status": "addressed",
                       "owner": "self-audit", "title": "t", "detail": "d",
                       "evidence": ["one", "two"]},
             "report": {"run_id": "self-audit:20261202-233249",
                        "generated": "2026-12-03T02:04:41+01:00",
                        "since": {"commit": "059e5a83"}},
             "seen": "2026-12-03T02:04:41+01:00", "left": ""},
    "F557B": {"kind": "finding",
              "entry": {"id": "F557b", "status": "settled", "title": "t", "detail": "d",
                        "evidence": "a bare string, as 44 live rows hold it",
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


def _home(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "routines"
    (home / "self-audit" / "audit").mkdir(parents=True)
    (home / ".control").mkdir()
    return home, home / "self-audit"


def _report(findings: list[dict], decisions: list[dict] | None = None,
            run: str = "self-audit:20261203-000000") -> dict:
    return {"schema": 1, "run_id": run, "generated": "2026-12-03T01:00:00+01:00",
            "since": {"commit": "abc"}, "summary": "", "findings": findings,
            "decisions": decisions or []}


def _item_hooks(home: Path) -> list:
    return [h for h in hookstore.read_hooks(home) if h.source == SOURCE]


@pytest.mark.parametrize("item_id", sorted(RECORDS))
def test_the_record_round_trips_through_its_hook(item_id):
    """Every shape the live store holds survives being read as a hook and written back. The
    shapes come from the FILE, not from a writer's idea of it: `entry` values that are a list
    in one row and a string in the next, a `None`, and an id whose case must not change.
    """
    record = RECORDS[item_id]
    assert record_of(hook_of_record(item_id, record)) == record


@pytest.mark.parametrize("item_id", sorted(RECORDS))
def test_the_round_trip_survives_the_on_disk_shape(item_id):
    """Through JSON and `from_record`, which is what the stream really holds — a round trip
    proven only in memory says nothing about the rows a later run reads back.
    """
    record = RECORDS[item_id]
    hook = hook_of_record(item_id, record)
    stored = from_record(json.loads(json.dumps(hook.as_record())))
    assert stored.id == item_id, "the id keeps the case the store keyed it by"
    assert record_of(stored) == record


def test_an_item_hook_declares_itself_in_the_source_vocabulary():
    assert SOURCE in SOURCES, "a row whose source is unknown is refused by test_hooks_store"


@pytest.mark.parametrize(("owner", "expected"), [
    ("scheduler-builder", "routine:scheduler-builder"),
    ("operator", "operator"),
    ("", "triage"),
])
def test_an_item_is_addressed_to_whoever_owns_it(owner, expected):
    """The fold by recipient (step 1) reaches items too: a finding owned by a routine is freight
    for that routine exactly as a report addressed to it is, and an unowned row is triage —
    which is what lets one reader fold findings, decisions and reports by who they concern.
    """
    entry = {"id": "F1", "status": "open", "title": "t", "detail": "d"}
    if owner:
        entry["owner"] = owner
    hook = hook_of_record("F1", {"kind": "finding", "entry": entry, "report": {}, "seen": "t",
                                 "left": ""})
    assert hook.addressee == expected


def test_a_live_row_is_open_on_the_stream_and_a_closed_one_settled():
    """The disposition carries what is OUTSTANDING without the stream having to know
    self-audit's status words: `open`/`in_progress` are owed, everything else is not.
    """
    def disposition(status: str) -> str:
        return hook_of_record("F1", {"kind": "finding", "entry": {"status": status},
                                     "report": {}, "seen": "t", "left": ""}).disposition

    assert [disposition(s) for s in ("open", "in_progress")] == ["open", "open"]
    assert [disposition(s) for s in ("addressed", "settled", "dropped", "")] == ["settled"] * 4


def test_the_record_store_is_the_stream_folded(tmp_path):
    """The whole step, measurable: observe a report, and the file the writer wrote must equal
    the fold of the hook stream alone. While that holds, the store is a derived view and the
    engine has one place that knows what an item is, even though the file's bytes are unchanged.
    The left side reads the FILE deliberately: since step 3 `read_records` IS the fold
    (`items/records`), writing it here would compare the fold with itself and pass however
    wrong the projection had gone — the one assertion this whole step rests on, turned vacuous.
    """
    home, _rd = _home(tmp_path)
    records.observe(home, _report([{"id": "F1", "status": "open", "title": "a",
                                         "detail": "d", "owner": "scheduler-builder"}],
                                       [{"id": "D1", "status": "settled", "title": "b",
                                         "detail": "d", "options": ["x"]}]))
    records.observe(home, _report([{"id": "F1", "status": "in_progress", "title": "a",
                                         "detail": "d", "owner": "scheduler-builder"}]))

    assert records.read_file_records(home) == rebuild(home)
    assert [h.id for h in _item_hooks(home) if h.id] == ["F1", "D1", "F1"]


def test_only_a_changed_row_is_written_whole(tmp_path):
    """What keeps the stream from growing by the whole ledger every night. A report holds ~700
    rows and is rewritten several times a day while almost none of them changed, so an
    observation writes an entry row only for a row that is new or different; the `observed` row
    carries the rest in a few bytes per id.
    """
    home, _rd = _home(tmp_path)
    rows = [{"id": "F1", "status": "open", "title": "a", "detail": "d"},
            {"id": "F2", "status": "open", "title": "b", "detail": "d"}]
    records.observe(home, _report(rows))
    after_first = len(_item_hooks(home))
    records.observe(home, _report(rows))
    records.observe(home, _report([{**rows[0], "status": "addressed"}, rows[1]]))

    entries = [h for h in _item_hooks(home) if h.id]
    observations = [h for h in _item_hooks(home) if not h.id]
    assert after_first == 3, "two entry rows and one observation"
    assert [h.id for h in entries] == ["F1", "F2", "F1"], "the unchanged report wrote no entry"
    assert len(observations) == 3, "one observation row each, whatever changed"


def test_a_row_dropped_while_live_is_a_loss_the_stream_reports(tmp_path):
    """`item_record_watch` files `item_dropped_live` off this return value, so the departure has
    to survive moving the facts onto the stream — it is derived from the `observed` row's id
    list rather than written per row, because a departure is a fact about the REPORT that
    omitted it.
    """
    home, _rd = _home(tmp_path)
    records.observe(home, _report([{"id": "F1", "status": "open", "title": "a",
                                         "detail": "d"},
                                        {"id": "F2", "status": "settled", "title": "b",
                                         "detail": "d"}]))
    dropped = records.observe(home, _report([{"id": "F3", "status": "open", "title": "c",
                                                   "detail": "d"}]))

    assert dropped == ["F1"], "only the LIVE departure is a loss"
    on_file = records.read_file_records(home)
    assert on_file["F1"]["left"] and on_file["F2"]["left"]
    assert on_file == rebuild(home)


def test_the_pre_stream_history_is_carried_over_once(tmp_path):
    """The store began in November and held 1,308 rows before the stream carried any of them.
    The one-shot seeds them from the records' own inverse, and is a no-op from its second call
    on — otherwise every observation would re-append the whole history.
    """
    home, _rd = _home(tmp_path)
    (home / ".control" / "item-records.json").write_text(json.dumps(RECORDS))

    records.observe(home, _report([{"id": "F1", "status": "open", "title": "a",
                                         "detail": "d"}]))
    seeded = [h.id for h in _item_hooks(home) if h.id]
    records.observe(home, _report([{"id": "F1", "status": "open", "title": "a",
                                         "detail": "d"}]))

    assert set(seeded) >= set(RECORDS), "every pre-stream record reached the stream"
    assert [h.id for h in _item_hooks(home) if h.id] == seeded, "no second seeding"
    on_file = records.read_file_records(home)
    assert on_file["F557B"] == RECORDS["F557B"], "a departed row keeps its departure stamp"
    assert on_file == rebuild(home)


def test_a_hook_write_failure_leaves_no_record_behind_it(tmp_path, monkeypatch):
    """The trade a source makes and a mirror does not: the record file must not move ahead of
    the stream it is derived from, so a failed hook write refuses the observation outright
    rather than keeping the projection alone.
    """
    def boom(*_a, **_k):
        raise OSError("the control directory is read-only")

    home, _rd = _home(tmp_path)
    monkeypatch.setattr(hookstore, "write", boom)

    with pytest.raises(OSError):
        records.observe(home, _report([{"id": "F1", "status": "open", "title": "a",
                                             "detail": "d"}]))
    assert records.read_file_records(home) == {}


def test_seeding_orders_the_history_by_when_it_was_seen(tmp_path):
    """An append-only stream means the later row is the later fact, so a backfill whose rows
    arrive out of order would make an old observation the newest one. Oldest `seen` first.
    """
    hooks = seed_hooks(RECORDS)
    assert [h.id for h in hooks] == ["F557B", "F994", "D328"]
    assert [h.ts for h in hooks] == sorted(h.ts for h in hooks)


def test_the_record_file_is_read_back_only_while_the_stream_holds_no_item(tmp_path, monkeypatch):
    """The seed is the one read of the record file, and it is taken only by an observation
    that finds no item row on the stream — never again once the stream carries the history."""
    home, _rd = _home(tmp_path)
    reads: list[int] = []
    real = records.read_file_records
    monkeypatch.setattr(records, "read_file_records",
                        lambda h: (reads.append(1), real(h))[1])
    row = {"id": "F1", "status": "open", "title": "a", "detail": "d"}
    records.observe(home, _report([row]))
    records.observe(home, _report([row]))
    assert len(reads) == 1
