"""Deferrals whose carrier closed without delivering them (the F324 loss mechanism)."""

from __future__ import annotations

from helpers import seed_report
from rsched.readmodels.items import lost_work

# --- the real rows, trimmed to what the check reads -----------------------------------------

F324 = {
    "id": "F324", "status": "addressed",
    "title": "Run-view sidebar cluster (collapsible panels, artifacts) — carries D98's panel",
    "detail": ("The shared collapsible-panel component closes R339/R340/R341 AND hosts the "
               "stopping-conditions panel deferred from 0.208.0. [20260826] ADDRESSED 0.230.0: "
               "new static/components/rail/rail.js renders BOTH the run and conversation views. "
               "Closes R339/R340/R341/F336."),
}
F336 = {
    "id": "F336", "status": "addressed",
    "title": "artifact registration",
    "detail": ("a run needs a way to REGISTER a produced file as a chat-visible artifact. "
               "Ships with the F324 sidebar increment. [20260826] ADDRESSED 0.230.0."),
}
DEFER_ROW = {
    "ts": "2026-08-21T01:20:00+02:00", "commit": "33b2c3a6", "items": ["D98", "F334"],
    "summary": ("0.208.0: semantic stopping conditions v1 (D98=A, F334) — engine/stopping.py "
                "store, state-digest section, finish gate. Sidebar panel deliberately deferred "
                "to the F324 shared-component build (next increment)."),
}
CLOSE_ROW = {
    "ts": "2026-08-26T22:00:00+02:00", "commit": "71cbe817", "items": ["F324"],
    "summary": ("0.230.0: new static/components/rail/rail.js renders BOTH views; every section "
                "collapses. Closes R339/R340/R341/F336."),
}


def test_it_finds_the_panel_that_f324_closed_without():
    got = lost_work.deferrals([F324, F336], [DEFER_ROW, CLOSE_ROW])
    assert len(got) == 1
    row = got[0]
    assert row["carrier"] == "F324" and row["carrier_status"] == "addressed"
    assert row["source_ids"] == ["D98", "F334"]
    assert row["source"] == "changelog 33b2c3a6"
    # the promise itself travels, so a reader judges the actual sentence rather than trusting
    # this module's opinion of it
    assert "Sidebar panel deliberately deferred" in row["promise"]


def test_f336_reads_as_delivered_because_the_closure_names_it():
    """The distinction the ledger could not draw by eye: F336 was deferred into F324 the same
    way, and F324's closure names it."""
    got = lost_work.deferrals([F324, F336], [DEFER_ROW, CLOSE_ROW])
    assert all("F336" not in o["source_ids"] for o in got)
    assert all(o["source"] != "finding F336" for o in got)


def test_an_open_carrier_is_not_an_orphan():
    """The deferral is still tracked BY the carrier — that is the system working."""
    assert lost_work.deferrals([{**F324, "status": "in_progress"}, F336],
                               [DEFER_ROW, CLOSE_ROW]) == []


def test_a_missing_carrier_is_not_flagged():
    """An id the report no longer carries (archived out) cannot be judged either way, and
    guessing would make every old row noise."""
    assert lost_work.deferrals([F336], [DEFER_ROW]) == []


def test_a_carrier_that_names_the_source_in_its_own_detail_counts_as_delivered():
    carrier = {"id": "F400", "status": "addressed",
               "detail": "shipped it, including the F401 piece deferred here"}
    row = {"ts": "t", "commit": "abc", "items": ["F401"],
           "summary": "the panel is deferred to F400"}
    assert lost_work.deferrals([carrier], [row]) == []


def test_an_item_never_flags_itself():
    """A closure note that names its own id ("F324 … deferred to F324") is a wording artefact,
    not a deferral."""
    f = {"id": "F500", "status": "addressed", "detail": "the rest is deferred to F500 later"}
    assert lost_work.deferrals([f], []) == []


def test_every_documented_phrasing_is_detected():
    """The vocabulary is the check's whole reach — a phrasing missing from it is a deferral
    this cannot see, so each one that exists in the ledger is pinned."""
    carrier = {"id": "F900", "status": "addressed", "detail": "shipped something else"}
    for phrasing in ("the panel ships with F900",
                     "the panel rides F900",
                     "the panel rides on F900",
                     "the panel is deferred to F900",
                     "the panel folded into F900",
                     "the panel carried into F900",
                     "the panel moves to F900"):
        row = {"ts": "t", "commit": "c", "items": ["F901"], "summary": phrasing}
        assert lost_work.deferrals([carrier], [row]), f"missed: {phrasing!r}"


def test_load_reads_the_audit_dir_and_survives_a_missing_one(tmp_path):
    import json

    assert lost_work.load_deferrals(tmp_path) == []            # no audit dir at all
    audit = tmp_path / "audit"
    audit.mkdir()
    seed_report(audit.parent, {"findings": [F324, F336]})
    (audit / "changelog.jsonl").write_text(
        json.dumps(DEFER_ROW) + "\n" + json.dumps(CLOSE_ROW) + "\n", encoding="utf-8")
    got = lost_work.load_deferrals(tmp_path)
    assert [o["carrier"] for o in got] == ["F324"]


def test_the_api_surfaces_it(api_client, make_routine):
    import json

    c, _tmp = api_client
    d = make_routine(slug="self-audit")
    audit = d / "audit"
    audit.mkdir()
    seed_report(audit.parent, {"findings": [F324, F336]})
    (audit / "changelog.jsonl").write_text(
        json.dumps(DEFER_ROW) + "\n" + json.dumps(CLOSE_ROW) + "\n", encoding="utf-8")
    # the deferral kind only: the server's own docs/designs.md also feeds `unrecorded-order` rows
    got = [o for o in c.get("/api/items/orphans").json() if o["kind"] == "deferral"]
    assert len(got) == 1 and got[0]["carrier"] == "F324"
    assert got[0]["source_ids"] == ["D98", "F334"]


# --- the second loss mechanism: an addressed report whose message was never written ----------


def test_an_addressed_report_with_no_message_in_the_inbox_is_surfaced(tmp_path):
    """D114: `file_report` writes the ledger row and the target's inbox message in one call, so
    an addressed report always has a message waiting. A row appended any OTHER way — an operator
    batch written straight to the stream — has a target and no message, so the target can never
    drain it and it counts as open forever. Twelve rows from the 2026-08-29 migration are that.
    """
    for slug in ("radar", "improver"):
        (tmp_path / slug / "inbox").mkdir(parents=True)
        (tmp_path / slug / "routine.yaml").write_text(f"slug: {slug}\n", encoding="utf-8")
    # delivered normally: the message is sitting in the inbox, waiting for the next run
    (tmp_path / "radar" / "inbox" / "msg-rep-R1.json").write_text("{}", encoding="utf-8")

    rows = [
        {"id": "R1", "target": "radar", "routine": "operator", "ts": "2026-08-29T10:00:00+02:00",
         "title": "waiting normally"},
        {"id": "R2", "target": "improver", "routine": "operator", "ts": "2026-08-29T11:00:00+02:00",
         "title": "batch-appended, never delivered"},
        {"id": "R3", "target": "gone", "routine": "operator", "ts": "2026-08-29T12:00:00+02:00",
         "title": "addressed to a routine that does not exist"},
        {"id": "R4", "target": "improver", "routine": "self-audit", "ts": "2026-08-30T09:00:00+02:00",
         "title": "already read", "delivered": {"ts": "…", "run_id": "improver:x"}},
        {"id": "R5", "target": "improver", "routine": "self-audit", "ts": "2026-08-30T10:00:00+02:00",
         "title": "withdrawn on purpose", "retracted": {"ts": "…"}},
        {"id": "R6", "routine": "self-audit", "ts": "2026-08-30T11:00:00+02:00",
         "title": "unaddressed — there is no delivery to miss"},
    ]
    # `installed` is the fleet as `registry.scan` keys it — the same fact the `unroutable`
    # count on this page judges on, shared since F768 so the two cannot disagree on a row.
    found = lost_work.undelivered(rows, tmp_path, {"radar", "improver"})
    assert [o["id"] for o in found] == ["R3", "R2"]          # newest first
    assert found[0]["target_installed"] is False and found[1]["target_installed"] is True
    assert all(o["kind"] == "undelivered" for o in found)


def test_an_undelivered_closure_is_not_a_lost_report(tmp_path):
    """A closure (answers + closes) is born settled — the terminal acknowledgment of an
    exchange, asking nothing back. An operator closure written straight to the stream
    (R1152-R1156, 2026-09-04) lacks an inbox file like any batch-appended row, but being
    settled is its whole point: there is nothing for the target to act on, so it is NOT lost
    work and must not sit in the 'addressed, never delivered' banner."""
    (tmp_path / "radar" / "inbox").mkdir(parents=True)
    (tmp_path / "radar" / "routine.yaml").write_text("slug: radar\n", encoding="utf-8")
    rows = [
        {"id": "R10", "target": "radar", "routine": "operator", "closes": True, "answers": "R9",
         "ts": "2026-09-04T10:00:00+02:00", "title": "Closed: your exposure is shut"},
        {"id": "R11", "target": "radar", "routine": "operator",
         "ts": "2026-09-04T11:00:00+02:00", "title": "a real undelivered work order"},
    ]
    found = lost_work.undelivered(rows, tmp_path)
    assert [o["id"] for o in found] == ["R11"]        # the closure excluded, the work order kept


def test_deferrals_are_listed_newest_first_by_instant_not_by_the_text_of_the_stamp():
    carrier = {"id": "F900", "status": "addressed", "detail": "shipped something else"}
    earlier = {"ts": "2026-10-25T02:30:00+02:00", "commit": "a", "items": ["F1"],
               "summary": "deferred to F900"}
    later = {"ts": "2026-10-25T02:10:00+01:00", "commit": "b", "items": ["F2"],
             "summary": "deferred to F900"}
    assert [o["source_ids"] for o in lost_work.deferrals([carrier], [earlier, later])] \
        == [["F2"], ["F1"]]
