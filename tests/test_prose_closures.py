"""F793: a live row some SETTLED report's prose claimed to dispose of — the third way work is
lost from this ledger.
"""
from __future__ import annotations

from helpers import hook_of_row, seed_reports
from rsched.hooks import store as hookstore
from rsched.readmodels.items.lost_work import load_prose_closures, prose_closures

# The R2886 / R2313 pair, as `ledger.read_reports` folds it (D177: the ROW keeps the detail
# whole, so the prose a settled report claimed with is still on disk).
CLAIMED = {"id": "R2313", "ts": "2026-10-07T18:10:00+02:00",
           "routine": "c-20261007-150942", "target": "scheduler-improvement-research",
           "title": "create_routine cannot REVISE an existing routine",
           "detail": "Two findings, filed together.",
           "delivered": {"ts": "2026-10-10T09:00:00+02:00",
                         "run_id": "scheduler-improvement-research:20261010-010003"}}
CLAIMANT = {"id": "R2886", "ts": "2026-10-24T03:03:10+02:00",
            "routine": "scheduler-improvement-research", "target": "self-audit",
            "title": "R2313 settled: finding 1 is answered by D198 and parked",
            "detail": "Closing R2313. Both halves disposed of, so nothing of it should be "
                      "re-derived as an open research question.",
            "answers": "R2743", "closes": True}


def test_a_settled_reports_prose_claim_on_a_still_live_row_is_flagged():
    """The whole finding, in one row of evidence: R2886 reads settled (`closes: true`), its
    opening words say it closed R2313, its fields name only R2743 — and R2313 is live."""
    found = prose_closures([CLAIMED, CLAIMANT])
    assert len(found) == 1, found
    flag = found[0]
    assert flag["kind"] == "prose-closure"
    assert flag["id"] == "R2313"                 # the row that is still live
    assert flag["claimed_by"] == "R2886"         # the settled report whose prose claimed it
    assert flag["claimed_by_routine"] == "scheduler-improvement-research"
    # only the routine a row was DELIVERED to can dispose of it, so the flag names it: without
    # the owner the reader cannot act, and the engine refuses anyone else's `settles`
    assert flag["owner"] == "scheduler-improvement-research"
    assert flag["title"] == CLAIMED["title"]     # what the live row is about
    assert "R2313" in flag["claim"]              # the claiming words themselves, for judgement


def test_the_claim_is_quoted_from_the_text_that_was_judged():
    """The quote is the title or the detail's OPENING SENTENCE — exactly the text
    `undisposed_claims` reads — so the banner never shows a reader prose the check did not
    judge, and never hides the prose it did.
    """
    in_detail = {**CLAIMANT, "title": "A note on the research queue"}
    assert prose_closures([CLAIMED, in_detail])[0]["claim"].startswith("Closing R2313.")
    in_title = {**CLAIMANT, "title": "Closing R2313 — both halves disposed of",
                "detail": "Argued at length below, with the evidence from R2743."}
    assert prose_closures([CLAIMED, in_title])[0]["claim"] == "Closing R2313 — both halves disposed of"


def test_a_claim_the_fields_actually_carry_is_not_flagged():
    """The accurate closure must stay silent, or the surface fires on every well-written one
    and is ignored within a week. `settles` disposes of the row; the prose is then true.
    """
    honest = {**CLAIMANT, "settles": ["R2313"]}
    assert prose_closures([CLAIMED, honest]) == []


def test_a_report_whose_prose_names_no_row_is_not_flagged():
    quiet = {**CLAIMANT, "title": "The gate skips the browser stage",
             "detail": "Evidence: the run log. No reply needed."}
    assert prose_closures([CLAIMED, quiet]) == []


def test_a_claim_by_a_report_that_is_itself_still_open_is_not_flagged():
    """The narrowing. An OPEN claimant is a live thread: the row is on somebody's worklist, the
    filing warning is in front of the author who can still add the field, and the pair is being
    worked. This surface exists for the case where that has stopped being true.
    """
    open_claimant = {k: v for k, v in CLAIMANT.items() if k not in ("closes", "answers")}
    assert prose_closures([CLAIMED, open_claimant]) == []


def test_a_retracted_claim_is_not_flagged():
    """Retraction unlinks a report on purpose — the same exclusion `lost_work.undelivered`
    makes. A withdrawn claim claims nothing, and its row is left to the ordinary backlog.
    """
    withdrawn = {**CLAIMANT, "retracted": {"ts": "2026-10-24T04:00:00+02:00"}}
    assert prose_closures([CLAIMED, withdrawn]) == []


def test_liveness_is_the_ledgers_own_reading():
    """One predicate, not a second opinion (the F768 discipline): the row's liveness is
    `threads.still_owed`, so a row ANOTHER report settled is not flagged here while the
    backlog counts it settled — two surfaces disagreeing about whether work is live is the
    defect this family of checks exists to end.
    """
    settled_by_someone_else = {"id": "R3100", "ts": "2026-10-26T10:00:00+02:00",
                               "routine": "self-audit", "target": "routine-improver",
                               "title": "Disposing of the stragglers", "detail": "Done.",
                               "settles": ["R2313"], "closes": True}
    assert prose_closures([CLAIMED, CLAIMANT, settled_by_someone_else]) == []


def test_a_claim_on_a_row_the_ledger_does_not_have_is_not_flagged():
    """A citation of an id no row carries (a typo, a trimmed file) has nothing to strand:
    `still_owed` only answers for rows the ledger holds.
    """
    assert prose_closures([{**CLAIMANT, "title": "Closing R9999", "detail": "Closing R9999."}]) == []


def test_each_pair_is_named_once_and_the_newest_claim_comes_first():
    second = {"id": "R2400", "ts": "2026-10-09T10:00:00+02:00", "routine": "self-audit",
              "target": "routine-improver", "title": "a second live row", "detail": "x"}
    later = {"id": "R2990", "ts": "2026-10-27T10:00:00+02:00", "routine": "self-audit",
             "target": "routine-improver", "closes": True, "answers": "R2500",
             "title": "Closing R2400 and R2400 again", "detail": "Closing R2400."}
    found = prose_closures([CLAIMED, CLAIMANT, second, later])
    assert [(f["claimed_by"], f["id"]) for f in found] == [("R2990", "R2400"), ("R2886", "R2313")]


def test_load_reads_the_live_stream_and_survives_a_missing_one(tmp_path):
    assert load_prose_closures(tmp_path) == []                            # no .control at all
    seed_reports(tmp_path, [CLAIMED, CLAIMANT])
    assert [o["id"] for o in load_prose_closures(tmp_path)] == ["R2313"]


def test_a_claim_on_the_stream_shows_even_when_its_ledger_projection_was_not_written(tmp_path):
    """The rows are read from the hook stream, so the stream vouches for the memo: watching only
    the projection file would serve the banner from before an append whose projection failed.
    """
    seed_reports(tmp_path, [CLAIMED])
    assert load_prose_closures(tmp_path) == []
    hookstore.write(tmp_path, hook_of_row(CLAIMANT))
    assert [o["id"] for o in load_prose_closures(tmp_path)] == ["R2313"]


def test_the_api_surfaces_it(api_client, make_routine):
    """The SECOND READER the hand-over asked for: `GET /api/items/orphans`, beside the two
    existing loss mechanisms, so a row stranded by a prose-only closure is visible to someone
    who is not the author of the closure.
    """
    c, tmp = api_client
    make_routine(slug="self-audit")
    seed_reports(tmp / "routines", [CLAIMED, CLAIMANT])

    got = c.get("/api/items/orphans").json()
    stranded = [o for o in got if o.get("kind") == "prose-closure"]
    assert len(stranded) == 1, got
    assert stranded[0]["id"] == "R2313" and stranded[0]["claimed_by"] == "R2886"
    assert stranded[0]["owner"] == "scheduler-improvement-research"
