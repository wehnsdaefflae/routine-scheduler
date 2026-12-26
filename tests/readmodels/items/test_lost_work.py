"""Work that left the ledger without becoming an open item anywhere is surfaced and quoted: a part put off to
an item that closed without it, a report whose message was never delivered, and a decided order
no row records."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import seed_report
from item_home import item_home, report, row, write_changelog
from rsched.items import records
from rsched.items.records import SELF_AUDIT_SLUG
from rsched.readmodels.items import facets, lost_work

CARRIER = row("F324", "addressed", detail="The shared panel component. Closes R339/F336.")
PUT_OFF = {"ts": "2026-08-21T01:20:00+02:00", "commit": "33b2c3a6e0", "items": ["D98", "F334"],
           "summary": "The finish gate ships. The side panel is deferred to the F324 build."}
CLOSED = {"ts": "2026-08-26T22:00:00+02:00", "commit": "71cbe817", "items": ["F324"],
          "summary": "The shared component renders both views. Closes R339/F336."}


def test_a_part_put_off_to_an_item_that_closed_without_it_is_surfaced():
    """With the promise itself, so a reader judges the sentence and not this check's opinion of it."""
    [lost] = lost_work.deferrals([CARRIER], [PUT_OFF, CLOSED])
    assert (lost["kind"], lost["carrier"], lost["carrier_status"]) == (
        "deferral", "F324", "addressed")
    assert (lost["source"], lost["source_ids"]) == ("changelog 33b2c3a6", ["D98", "F334"])
    assert "side panel is deferred" in lost["promise"]


@pytest.mark.parametrize(("findings", "rows"), [
    pytest.param([CARRIER, row("F336", "addressed", detail="Ships with the F324 build.")],
                 [CLOSED], id="the-closing-change-names-it"),
    pytest.param([{**CARRIER, "detail": "shipped, the D98 panel with it"}], [PUT_OFF],
                 id="the-carriers-own-words-name-it"),
    pytest.param([{**CARRIER, "status": "in_progress"}], [PUT_OFF, CLOSED],
                 id="the-carrier-is-open-and-still-tracks-it"),
    pytest.param([], [PUT_OFF], id="the-carrier-is-not-in-the-report-to-be-judged"),
    pytest.param([row("F500", "addressed", detail="the rest is deferred to F500 later")], [],
                 id="an-item-names-itself")])
def test_a_part_that_is_tracked_or_delivered_is_not_lost(findings, rows):
    """A check that flagged these would be noise."""
    assert lost_work.deferrals(findings, rows) == []


@pytest.mark.parametrize("words", ["ships with", "rides", "rides on", "is deferred to",
                                   "folded into", "carried into", "moves to"])
def test_every_way_the_ledger_puts_work_off_is_read(words):
    """One missing from the list is work the check cannot see."""
    change = {**PUT_OFF, "summary": f"the panel {words} F324"}
    assert lost_work.deferrals([CARRIER], [change])


def test_the_newest_is_first_by_instant():
    """Across the end of summer time the stamps' text sorts the other way round."""
    earlier = {**PUT_OFF, "ts": "2026-10-25T02:30:00+02:00", "commit": "a", "items": ["F1"]}
    later = {**PUT_OFF, "ts": "2026-10-25T02:10:00+01:00", "commit": "b", "items": ["F2"]}
    assert [o["source_ids"] for o in lost_work.deferrals([CARRIER], [earlier, later])] == [
        ["F2"], ["F1"]]


def test_the_findings_are_read_from_the_stream(tmp_path):
    """The rows above the list are then those in it: the report file holds another carrier here. A home
    without a ledger has lost nothing."""
    assert lost_work.load_deferrals(tmp_path / "none" / SELF_AUDIT_SLUG) == []
    home = item_home(tmp_path)
    seed_report(home / SELF_AUDIT_SLUG, report(row("F900", "addressed")))
    records.observe(home, report(CARRIER))
    write_changelog(home, PUT_OFF, {**PUT_OFF, "summary": "the rest is deferred to F900"})
    assert [o["carrier"] for o in lost_work.load_deferrals(home / SELF_AUDIT_SLUG)] == ["F324"]


# ---- undelivered -------------------------------------------------------------------------

def _filed(report_id: str, target: str = "radar", **extra: object) -> dict:
    return {"id": report_id, "target": target, "routine": "operator", "title": report_id,
            "ts": f"2026-08-29T1{int(report_id[1:]) % 10}:00:00+02:00", **extra}


def test_an_addressed_report_without_its_message_can_never_be_read(tmp_path):
    """Filing writes both, so a row without one was written some other way and would count as open for
    ever. One read, withdrawn, taken over or closing lost its message on purpose, and one
    addressed to nobody never had any."""
    inbox = tmp_path / "radar" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "msg-rep-R1.json").write_text("{}", encoding="utf-8")
    stamp = {"ts": "2026-08-30T10:00:00+02:00"}
    rows = [_filed("R1"), _filed("R2"), _filed("R3", "gone"), _filed("R4", delivered=stamp),
            _filed("R5", retracted=stamp), _filed("R6", ""), _filed("R7", superseded=stamp),
            _filed("R8", closes=True, answers="R9")]
    assert [(o["kind"], o["id"], o["target_installed"])
            for o in lost_work.undelivered(rows, tmp_path, {"radar"})] == [
        ("undelivered", "R3", False), ("undelivered", "R2", True)]


@pytest.mark.parametrize(("target", "installed", "gone"), [
    pytest.param("radar", {"radar"}, False, id="a-slug-the-daemon-fires"),
    pytest.param("radar-v2", {"radar"}, True, id="a-directory-is-not-a-slug"),
    pytest.param("old", {"radar"}, True, id="an-archived-routine-is-no-routine"),
    pytest.param("radar", (), False, id="nothing-is-judged-without-the-fleet")])
def test_the_banner_and_the_count_agree_on_who_is_gone(tmp_path, target, installed, gone):
    """Both ask the daemon's own list: a routine it holds as `radar` lives in `radar-v2` here."""
    for folder, slug in (("radar-v2", "radar"), (".archive/old-1", "old")):
        (tmp_path / folder / "inbox").mkdir(parents=True)
        (tmp_path / folder / "routine.yaml").write_text(f"slug: {slug}\n", encoding="utf-8")
    [lost] = lost_work.undelivered([_filed("R1", target)], tmp_path, installed)
    item = {"type": "report", "status": "open", "to": target, "id": "R1"}
    assert (not lost["target_installed"], facets.unroutable(item, installed)) == (gone, gone)


# ---- a decided order no row records --------------------------------------------------------

ORDER = "Undo a run (decided 2026-10-08, in conversation)"


@pytest.mark.parametrize(("items", "lost"), [
    pytest.param([row("D300", type="decision", detail='Decided: "Every write goes through git"')],
                 [ORDER], id="no-row-quotes-it"),
    pytest.param([row("D301", type="decision", title=ORDER.upper())], [], id="quoted-whole"),
    pytest.param([row("F301", type="finding", detail="builds undo a run")], [],
                 id="quoted-without-its-parenthesis"),
    pytest.param([], [], id="no-ledger-to-record-it"),
    pytest.param([row("R1", type="report")], [], id="a-report-is-no-ledger-row")])
def test_an_order_no_row_quotes_is_unrecorded(tmp_path, items, lost):
    """The heading of a design that was decided and is not built. A repository without the file has
    none."""
    assert lost_work.unrecorded_orders(tmp_path, items) == []
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "designs.md").write_text(f"# Designs\n\n## {ORDER}\n\nspec\n", encoding="utf-8")
    assert lost_work.unrecorded_orders(tmp_path, items) == [
        {"kind": "unrecorded-order", "heading": h} for h in lost]


def test_the_route_serves_what_was_lost(api_client, make_routine):
    """All kinds in one list; the server's own designs add theirs."""
    client, tmp = api_client
    make_routine(slug=SELF_AUDIT_SLUG)
    home: Path = item_home(tmp)
    seed_report(home / SELF_AUDIT_SLUG, report(CARRIER))
    write_changelog(home, PUT_OFF, CLOSED)
    [lost] = [o for o in client.get("/api/items/orphans").json() if o["kind"] == "deferral"]
    assert (lost["carrier"], lost["source_ids"]) == ("F324", ["D98", "F334"])
