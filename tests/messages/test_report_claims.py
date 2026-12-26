"""A report whose words say it closed a row while none of its fields does: its author is told in the
turn that could still add the field."""

from __future__ import annotations

import pytest

from report_fleet import MENDER, TRIAGE, ReportFleet
from rsched.engine.observations.render import format_observation
from rsched.messages.reports.claims import undisposed_claims


@pytest.mark.parametrize(("title", "claimed"), [
    ("Closing R2313. Both halves disposed of", ["R2313"]),
    ("R2313 is closed by this", ["R2313"]),
    ("Settled: R900 needed no code", ["R900"]),
    ("Disposing of R12 and R13 here", ["R12", "R13"]),
    ("This closes R44", ["R44"]),
    ("Measured while building R2313", []),
    ("R2313 is why I am writing", []),
    ("The evidence is in R2313 and R2400", []),
    ("Follow-up to R2313: the second half", []),
    ("R2313's premise is stale", []),
    ("The gate skips the browser stage", []),
])
def test_a_verb_of_closing_beside_an_id_is_a_claim(title, claimed):
    """An id cited as evidence claims nothing, and a check that fired on every report about the
    ledger would be ignored."""
    assert undisposed_claims(title=title, detail="", disposed=()) == claimed


@pytest.mark.parametrize(("title", "disposed", "claimed"), [
    ("Closing R2313", ("R2313",), []),
    ("Closing R2313 and R900", ("r2313", "R900"), []),
    ("Closing R2313. Both halves disposed of", ("R2743",), ["R2313"]),
])
def test_an_id_a_field_does_dispose_of_is_no_claim(title, disposed, claimed):
    """Saying what was done is accurate. Answering one row while claiming another is not."""
    assert undisposed_claims(title=title, detail="", disposed=disposed) == claimed


@pytest.mark.parametrize(("detail", "claimed"), [
    ("This is the fix you asked for. It also closes R77, by the way.", []),
    ("Closing R77. The rest is detail. And R88 is closed too.", ["R77"]),
    ("Closing R5. Closing R5 as well.", ["R5"]),
])
def test_only_the_first_sentence_of_the_detail_is_read(detail, claimed):
    """A report states there what it does. The body argues about rows for paragraphs."""
    assert undisposed_claims(title="A fix for R9", detail=detail, disposed=()) == claimed


def test_an_id_claimed_twice_is_named_once():
    assert undisposed_claims(title="Closing R5", detail="Closing R5 as well.",
                             disposed=()) == ["R5"]


def test_the_author_is_told_and_the_report_filed_all_the_same(tmp_path):
    """The recipient sees a live row it may not close, and nobody else compares the two. It is no
    refusal, since the words may be a citation read as a claim."""
    fleet = ReportFleet(tmp_path)
    for _ in range(2):
        fleet.report(MENDER, target=TRIAGE)
    claimed = fleet.report(TRIAGE, "Closing R2313. Both halves disposed of", target=MENDER,
                           answers="R1", closes=True)
    assert claimed["filed"] and claimed["claimed_not_disposed"] == ["R2313"]
    told = format_observation(claimed)
    assert "R2313" in told and "that row stays" in told
    assert "`answers`, `settles` and `supersedes` name none of them" in told
    accurate = fleet.report(TRIAGE, "Closing R2: built and shipped", target=MENDER,
                            answers="R2", closes=True)
    assert accurate["filed"] and "claimed_not_disposed" not in accurate
    assert "name none of them" not in format_observation(accurate)
