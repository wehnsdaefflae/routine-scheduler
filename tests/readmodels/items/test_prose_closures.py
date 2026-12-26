"""A live report that a settled one's words claim to have disposed of, while its fields do not, is surfaced:
nothing else says that nobody will come back to it."""

from __future__ import annotations

import pytest

from helpers import hook_of_row, seed_reports
from rsched.hooks import store as hookstore
from rsched.readmodels.items.lost_work import load_prose_closures, prose_closures

CLAIMED = {"id": "R2313", "ts": "2026-10-07T18:10:00+02:00", "routine": "alpha",
           "target": "research", "title": "a routine cannot be revised", "detail": "Two findings.",
           "delivered": {"ts": "2026-10-10T09:00:00+02:00", "run_id": "research:1"}}
CLAIMANT = {"id": "R2886", "ts": "2026-10-24T03:03:10+02:00", "routine": "research",
            "target": "self-audit", "title": "A note on the queue",
            "detail": "Closing R2313. Both halves are disposed of.",
            "answers": "R2743", "closes": True}


def test_a_live_row_a_settled_reports_words_claim_is_surfaced():
    """With who claimed it and with whom it still waits, who alone can settle it."""
    [flag] = prose_closures([CLAIMED, CLAIMANT])
    assert (flag["kind"], flag["id"], flag["title"]) == (
        "prose-closure", "R2313", CLAIMED["title"])
    assert (flag["claimed_by"], flag["claimed_by_routine"], flag["owner"]) == (
        "R2886", "research", "research")


@pytest.mark.parametrize(("title", "detail", "quoted"), [
    ("A note on the queue", "Closing R2313. Both halves are gone.", "Closing R2313."),
    ("Closing R2313 — both halves", "Argued below.", "Closing R2313 — both halves")])
def test_the_words_shown_are_the_words_that_were_judged(title, detail, quoted):
    """The title, or the first sentence of the detail."""
    [flag] = prose_closures([CLAIMED, {**CLAIMANT, "title": title, "detail": detail}])
    assert flag["claim"] == quoted


@pytest.mark.parametrize("rows", [
    pytest.param([CLAIMED, {**CLAIMANT, "settles": ["R2313"]}], id="its-fields-say-so-too"),
    pytest.param([CLAIMED, {**CLAIMANT, "detail": "R2313 is still looked at."}],
                 id="it-is-named-and-not-claimed"),
    pytest.param([CLAIMED, {**CLAIMANT, "closes": False, "answers": ""}],
                 id="the-claimant-is-open-and-can-still-add-the-field"),
    pytest.param([CLAIMED, {**CLAIMANT, "retracted": {"ts": "2026-10-24T04:00:00+02:00"}}],
                 id="the-claim-was-withdrawn"),
    pytest.param([CLAIMED, CLAIMANT, {**CLAIMANT, "id": "R3100", "detail": "Done.",
                                      "settles": ["R2313"]}], id="another-report-settled-it"),
    pytest.param([{**CLAIMANT, "detail": "Closing R9999."}], id="no-such-row")])
def test_a_claim_that_strands_nothing_is_not_surfaced(rows):
    """Or the banner would show on every closure that was written well."""
    assert prose_closures(rows) == []


def test_a_pair_is_named_once_and_the_newest_claim_is_first():
    """However often its words say it."""
    second = {**CLAIMED, "id": "R2400"}
    later = {**CLAIMANT, "id": "R2990", "ts": "2026-10-27T10:00:00+02:00",
             "title": "Closing R2400 and R2400 again", "detail": "Closing R2400."}
    assert [(f["claimed_by"], f["id"])
            for f in prose_closures([CLAIMED, CLAIMANT, second, later])] == [
        ("R2990", "R2400"), ("R2886", "R2313")]


def test_a_claim_shows_from_the_stream_before_the_ledger_file_has_it(tmp_path):
    """The rows are read from the stream, so it is what vouches for a kept answer: the file may have
    missed the append. A home without either has none."""
    assert load_prose_closures(tmp_path) == []
    seed_reports(tmp_path, [CLAIMED])
    assert load_prose_closures(tmp_path) == []
    hookstore.write(tmp_path, hook_of_row(CLAIMANT))
    assert [o["id"] for o in load_prose_closures(tmp_path)] == ["R2313"]


def test_the_route_serves_it_beside_the_other_losses(api_client, make_routine):
    """To somebody other than its author."""
    client, tmp = api_client
    make_routine(slug="self-audit")
    seed_reports(tmp / "routines", [CLAIMED, CLAIMANT])
    [lost] = [o for o in client.get("/api/items/orphans").json() if o["kind"] == "prose-closure"]
    assert (lost["id"], lost["claimed_by"], lost["owner"]) == ("R2313", "R2886", "research")
