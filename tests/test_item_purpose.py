"""What a maintenance row is FOR (`readmodels/items/item_purpose.py`): something RAISED about this
instance, or a move in an EXCHANGE between routines — the operator's *"we need to separate
internal issues from intra routine communication"* (2026-12-23), measured that day as 1,716 of
3,837 served `R` rows being replies, all under one `reports` chip. These guards are the one rule
that separates them, and the two shapes that must NOT be read as talk: a report that takes
earlier rows over, and a run's own summary.
"""

from __future__ import annotations

from helpers import seed_report, seed_reports
from rsched.core import memo
from rsched.readmodels.items import item_counts, item_purpose
from rsched.readmodels.items import items as items_model


def _report(report_id: str, **extra: object) -> dict:
    return {"id": report_id, "type": "report", "status": "open", "title": "", "detail": "",
            "addressed": [], "origin": {"routine": "self-audit"}, **extra}


def test_a_reply_is_an_exchange_whichever_face_it_carries():
    """The three faces of a reply, all of them meaning "this row exists because another did":
    the one-to-one `answers`, the many-rows `settles`, and the terminal `closes`.
    """
    assert item_purpose.of_report(_report("R1", answers="R0")) == item_purpose.EXCHANGE
    assert item_purpose.of_report(_report("R2", settles=["R0", "R9"])) == item_purpose.EXCHANGE
    assert item_purpose.of_report(_report("R3", closes=True)) == item_purpose.EXCHANGE


def test_a_report_that_raises_something_is_an_issue():
    assert item_purpose.of_report(_report("R4")) == item_purpose.ISSUE


def test_taking_earlier_rows_over_is_not_talk():
    """`supersedes` is deliberately NOT an exchange face. Folding rows makes this report their
    THREAD rather than ending it (docs/items.md § Reports), so a correction that takes an
    earlier report over is still somebody's problem to solve — R4308 superseding R4307 is the
    live specimen, and reading it as communication would hide an unbuilt item behind a chip
    for finished traffic.
    """
    assert item_purpose.of_report(_report("R4308", supersedes=["R4307"])) == item_purpose.ISSUE


def test_findings_and_decisions_are_issues_and_a_summary_is_neither():
    """A finding or a decision is raised about this instance and can be a reply to nothing. A
    run's finish summary is not a maintenance item at all: giving it either name would put a
    number on the page that answers no question.
    """
    assert item_purpose.of_item({"type": "finding"}) == item_purpose.ISSUE
    assert item_purpose.of_item({"type": "decision"}) == item_purpose.ISSUE
    assert item_purpose.of_item({"type": "summary"}) == item_purpose.NONE
    assert item_purpose.NONE == ""


def test_the_purpose_survives_the_row_being_settled():
    """A purpose says what a row was FOR and never changes; a status says how far it has got.
    An issue that has been answered is still an issue — otherwise the chip would empty itself
    as the backlog was worked, which is the failure the `active` chip already exists to avoid.
    """
    answered = _report("R5", status="settled", answered_by="R6")
    assert item_purpose.of_report(answered) == item_purpose.ISSUE


ROWS = [
    {"id": "F1", "type": "finding", "status": "open", "title": "", "detail": "",
     "addressed": [], "origin": {}},
    {"id": "S1", "type": "summary", "status": "open", "title": "", "detail": "",
     "addressed": [], "origin": {}},
    _report("R10"),
    _report("R11", answers="R10", status="settled"),
    _report("R12", closes=True, settles=["R10"]),
]


def test_annotate_stamps_every_row_before_anything_filters_or_counts():
    rows = [dict(r) for r in ROWS]
    item_purpose.annotate(rows)
    assert [r["purpose"] for r in rows] == ["issue", "", "issue", "exchange", "exchange"]


def test_the_filter_and_the_count_agree_about_the_same_rows():
    """The contract that makes a chip honest: the number on it is the number of rows clicking
    it yields. A purpose query matches no summary, the way an `owner` query matches none.
    """
    rows = [dict(r) for r in ROWS]
    item_purpose.annotate(rows)
    counts = item_counts.counts(rows)["purpose"]
    assert counts == {"issue": 2, "exchange": 2}
    for purpose, number in counts.items():
        assert len(items_model.filter_items(rows, purpose=purpose)) == number
    # the summary is in neither, so the two numbers do not sum to the row total
    assert sum(counts.values()) == len(rows) - 1


def test_api_items_carries_the_purpose_split_and_filters_by_it(api_client, make_routine):
    """The HANDLER's half: the rows are stamped before anything filters or counts them, so the
    served payload carries both numbers and `?purpose=` yields exactly those rows. The pure rule
    above cannot catch a missing `annotate` call — this is the guard that can.
    """
    c, tmp = api_client
    make_routine("uir")
    routines = tmp / "routines"
    audit = routines / "self-audit" / "audit"
    audit.mkdir(parents=True)
    seed_report(audit.parent, {"schema": 1, "run_id": "self-audit:1",
                               "generated": "2026-12-23T01:00:00+01:00",
                               "findings": [{"id": "F1", "severity": "problem", "title": "raised",
                                             "detail": "", "status": "open"}],
                               "decisions": []})
    (routines / ".control").mkdir(parents=True, exist_ok=True)
    seed_reports(routines, [
        {"id": "R1", "ts": "2026-12-22T08:00:00+01:00", "routine": "uir", "run_id": "uir:1",
         "title": "a util blew up", "detail": "", "target": "self-audit"},
        {"id": "R2", "ts": "2026-12-23T08:00:00+01:00", "routine": "self-audit",
         "run_id": "self-audit:1", "title": "fixed and shipped", "detail": "",
         "target": "uir", "answers": "R1", "closes": True},
    ])
    memo.reset()

    # NO status/type filter is the API's "everything": the page's `all` sentinel is the page's
    # own translation of an emptied chip, and this endpoint reads `status` as a literal comma
    # list — `?status=all` asks for rows whose status is the word "all", which is none of them.
    data = c.get("/api/items").json()
    assert data["counts"]["purpose"] == {"issue": 2, "exchange": 1}
    assert {i["id"]: i["purpose"] for i in data["items"]} == {"F1": "issue", "R1": "issue",
                                                              "R2": "exchange"}
    assert [i["id"] for i in c.get("/api/items?purpose=exchange").json()["items"]] == ["R2"]
    assert sorted(i["id"] for i in c.get("/api/items?purpose=issue").json()["items"]) \
        == ["F1", "R1"]
