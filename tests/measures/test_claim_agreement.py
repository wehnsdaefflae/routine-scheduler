"""How often the decision model and the prose judge agreed on one routine's claims, read live from
the stream their comparisons are filed in."""

from __future__ import annotations

import pytest

from ctx_builders import make_ctx
from helpers import server_config
from rsched.core.paths import append_jsonl
from rsched.engine.models import screening
from rsched.measures.decision_shadow import (
    MIN_PAIRS,
    SHADOW_FILE,
    WINDOW,
    ClaimAgreement,
    claim_agreement,
)

SLUG = "a-routine"


def _file(home, *agreements, site="finish", slug=SLUG):
    append_jsonl(home / ".control" / SHADOW_FILE,
                 *({"site": site, "routine": slug, "agree": agree} for agree in agreements))


def test_a_pair_is_a_claim_both_models_answered_as_the_writer_files_it(tmp_path):
    """Through the real writer: the two agree when the probability read at the stream's own
    threshold says what the judge said. A claim only one of them answered is no pair."""
    ctx = make_ctx(tmp_path, slug=SLUG, server=server_config(
        routines_home=tmp_path, decision_model="jev", decision_media_model="",
        decision_models={"jev": object()}))
    screen = {"supported": 0.6, "refuted": 0.4, "passed-wrongly": 0.6, "failed-wrongly": 0.4,
              "unanswered": None}
    claims = [{"id": claim_id, "text": claim_id} for claim_id in screen]
    said = {"supported": True, "refuted": False, "passed-wrongly": False, "failed-wrongly": True,
            "unanswered": True}
    screening.compare_claims(ctx, question="q", evidence="e", claims=claims,
                             chat_supported=said, screen=screen)
    assert claim_agreement(tmp_path, SLUG) == ClaimAgreement(agreed=2, compared=4)
    screening.compare_claims(ctx, question="q", evidence="e", claims=claims, chat_supported={},
                             screen=screen, judge_skipped=True)
    assert claim_agreement(tmp_path, SLUG).compared == 4


def test_only_this_routines_finish_claims_count(tmp_path):
    _file(tmp_path, True, True)
    _file(tmp_path, False, site="refusal")
    _file(tmp_path, False, slug=f"{SLUG}-two")
    assert claim_agreement(tmp_path, SLUG) == ClaimAgreement(agreed=2, compared=2)


@pytest.mark.parametrize(("agreed", "compared", "admits"), [
    (MIN_PAIRS, MIN_PAIRS, True), (MIN_PAIRS - 1, MIN_PAIRS - 1, False),
    (WINDOW - 1, WINDOW, False), (0, 0, False)],
    ids=["enough", "too-few", "one-disagreement", "nothing"])
def test_only_unanimity_over_enough_pairs_admits(agreed, compared, admits):
    assert ClaimAgreement(agreed=agreed, compared=compared).admits is admits


def test_a_disagreement_counts_until_a_window_of_newer_pairs_agrees(tmp_path):
    """The one way back: the judge runs on every finish meanwhile, so the pairs keep coming."""
    _file(tmp_path, *[True] * WINDOW, False)
    assert not claim_agreement(tmp_path, SLUG).admits
    _file(tmp_path, *[True] * (WINDOW - 1))
    assert claim_agreement(tmp_path, SLUG) == ClaimAgreement(agreed=WINDOW - 1, compared=WINDOW)
    _file(tmp_path, True)
    assert claim_agreement(tmp_path, SLUG).admits


def test_a_missing_stream_is_no_pairs_and_an_unreadable_one_says_so(tmp_path):
    """Unknown stays visibly unknown: the page must not call a broken read "no pairs yet"."""
    assert claim_agreement(tmp_path, SLUG) == ClaimAgreement(agreed=0, compared=0)
    (tmp_path / ".control" / SHADOW_FILE).mkdir(parents=True)
    unreadable = claim_agreement(tmp_path, SLUG)
    assert not unreadable.readable and not unreadable.admits


def test_a_damaged_row_hides_no_other(tmp_path):
    _file(tmp_path, True)
    with (tmp_path / ".control" / SHADOW_FILE).open("ab") as stream:
        stream.write(f'{{"routine": "{SLUG}", "site": "fin\xff\n["{SLUG}"]\n'.encode("latin-1"))
    _file(tmp_path, False)
    assert claim_agreement(tmp_path, SLUG) == ClaimAgreement(agreed=1, compared=2)
