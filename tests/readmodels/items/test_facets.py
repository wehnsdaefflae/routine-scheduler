"""The axes the Messages page counts and filters by: a chip's number is the number of rows it shows, and the
page's headline is split by who can act on what it counts."""

from __future__ import annotations

import pytest

from rsched.readmodels.items import facets

READERS, INSTALLED = {"radar", "builder"}, {"radar", "builder", "switched-off", "self-audit"}


def _item(item_id: str, status: str = "open", **extra: object) -> dict:
    kind = {"F": "finding", "D": "decision", "R": "report", "s": "summary"}[item_id[0]]
    return {"id": item_id, "type": kind, "status": status, "title": "", "detail": "",
            "addressed": [], "origin": {"routine": "self-audit"}, **extra}


ROWS = [
    _item("F1", "in_progress", owner="builder"), _item("F2", owner="self-audit"),
    _item("F3", "addressed", owner="builder"), _item("F4", "recurred", owner="builder"),
    _item("D1", owner="operator"), _item("D2", "in_progress"),
    _item("R1", title="clobbered a file", origin={"routine": "improver"}),
    _item("R2", to="radar"), _item("R3", "in_progress", to="builder", answers="R1"),
    _item("R4", to="switched-off"), _item("R5", to="deleted", closes=True),
    _item("R6", superseded={"by": "R1"}, title="folded in"),
    _item("s:1"), _item("s:2", "settled")]


def _ids(**query: object) -> list[str]:
    return [i["id"] for i in facets.filter_items(ROWS, **query)]


def test_the_outstanding_rows_are_split_by_how_they_leave_the_list():
    """A summary by being read, a folded report with its carrier, one in transit by its target's next run,
    one to a routine that is gone by nobody but a person: added up, the number could not reach
    zero by working on it. Only the rest is a worklist, and it is split by who must act."""
    active = facets.counts(ROWS, readers=READERS, installed=INSTALLED)["active"]
    assert active == {"worklist": 8, "unread": 1, "folded": 1, "unroutable": 1, "in_transit": 1,
                      "by_owner": {"builder": 3, "operator": 1, "self-audit": 1,
                                   "switched-off": 1, "triage": 1, "unassigned": 1}}
    assert next(iter(active["by_owner"])) == "builder"       # the longest list first


def test_nothing_is_said_about_a_fleet_nobody_named():
    """Without it no report is in transit and none is addressed to a routine that is gone."""
    active = facets.counts(ROWS)["active"]
    assert (active["in_transit"], active["unroutable"]) == (0, 0)
    assert active["by_owner"]["deleted"] == active["by_owner"]["radar"] == 1


def test_every_type_status_and_purpose_is_counted():
    """Over all the rows, a filter or none."""
    counted = facets.counts(ROWS)
    assert counted["type"] == {"finding": 4, "decision": 2, "report": 6, "summary": 2}
    assert counted["status"] == {"in_progress": 3, "open": 8, "addressed": 1, "recurred": 1,
                                 "settled": 1}
    assert counted["purpose"] == {"issue": 10, "exchange": 2}


@pytest.mark.parametrize("axis", ["type", "status", "purpose"])
def test_a_chips_number_is_the_number_of_rows_it_shows(axis):
    """The count and the filter read one predicate."""
    keyword = {"type": "type_"}.get(axis, axis)
    for value, number in facets.counts(ROWS)[axis].items():
        assert len(facets.filter_items(ROWS, folded=True, **{keyword: value})) == number


def test_an_owner_is_read_and_never_guessed():
    """A report's is whom it is addressed to, or triage; a finding or decision that names none is
    unassigned, whatever its status. A summary has none to be asked for."""
    assert [facets.owner_of(i) for i in (_item("R8", to="hub"), _item("R9"), _item("D9"))] == [
        "hub", facets.TRIAGE, facets.UNASSIGNED]
    assert _ids(owner="builder") == ["F1", "F3", "F4", "R3"]
    assert _ids(owner="triage") == ["R1"]
    assert _ids(owner="unassigned") == ["D2"]


@pytest.mark.parametrize(("item", "purpose"), [
    (_item("R1", answers="R0"), "exchange"), (_item("R1", settles=["R0", "R9"]), "exchange"),
    (_item("R1", closes=True), "exchange"), (_item("R1"), "issue"),
    (_item("R1", supersedes=["R0"]), "issue"), (_item("R1", "settled", answered_by="R6"), "issue"),
    (_item("F1"), "issue"), (_item("D1"), "issue"), (_item("s:1"), "")])
def test_what_a_row_is_for_is_read_off_how_it_was_filed(item, purpose):
    """A reply is a move in an exchange. A report that takes others over is their thread, so a problem
    still; an issue that was answered was one; a summary is neither."""
    facets.stamp_purpose([item])
    assert item["purpose"] == purpose


def test_the_filters_narrow_together():
    """Statuses are a list, a search reads the changelog's words as well, and who filed a report is
    not whom it is addressed to."""
    assert _ids(status="in_progress, recurred") == ["F1", "F4", "D2", "R3"]
    assert _ids(type_="report", status="in_progress") == ["R3"]
    assert (_ids(routine="improver"), _ids(target="improver")) == (["R1"], [])
    assert (_ids(target="radar"), _ids(search="CLOBBERED")) == (["R2"], ["R1"])
    archived = _item("F9", "addressed", addressed=[{"summary": "F9 revisited"}])
    assert facets.filter_items([archived], search="revisited") == [archived]


def test_a_report_taken_over_is_hidden_from_browsing_alone():
    """It cannot be answered and settles with its carrier; looked for by its words, or asked for, it is
    there."""
    assert "R6" not in _ids(type_="report")
    assert "R6" in _ids(type_="report", folded=True)
    assert _ids(search="folded in") == ["R6"]
