"""An answered decision whose `config_patch` is still not applied is a STATE on the page
(R3862). Choosing an option on a decision card never submits its patch, and nothing told him a
second click was owed: four answered config decisions of his never reached a file, each for one
to ten days. He chose to see it as a band here rather than as silence — and a band that cannot
be cleared is noise, so the state has two exits: `approve & apply`, or dismiss the patch.
"""

import json

from playwright.sync_api import expect

CAPTION = "the config change is still not applied"
HEADS = ".q-group-head"
PATCH = {"budgets": {"max_turns": 600}}


def _answered(ui, qid, question, answer="Ok", patch=PATCH, **verdict):
    """One answered deferred question carrying a patch, as the engine and the answer POST
    leave it: the record in `questions/pending`, the operator's words in `inbox/`."""
    ui.seed_question("uir", qid, question, extra={"config_patch": patch})
    inbox = ui.routine_dir("uir") / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / f"answer-{qid}.json").write_text(
        json.dumps({"qid": qid, "text": answer, "source": "web", "ts": "t", **verdict}),
        encoding="utf-8")
    return inbox / f"answer-{qid}.json"


def test_an_answered_decision_whose_patch_is_unapplied_waits_in_its_own_band(ui, ui_page):
    """The whole point. He answered, the config change is NOT live, and the page says so in
    his own terms instead of filing the row under Settled with everything he is done with."""
    _answered(ui, "q-unapplied", "Raise the turn budget to 600?",
              config_patch_applied=False)

    ui_page.goto(f"{ui.url}/#/questions")
    head = ui_page.locator(HEADS, has_text="Unapplied")
    expect(head).to_have_count(1)
    expect(head).to_contain_text(CAPTION)
    expect(ui_page.locator(HEADS, has_text="Settled")).to_have_count(0)

    card = ui_page.locator(".question-item", has_text="Raise the turn budget to 600")
    expect(card).to_be_visible()
    # it is NOT re-presented as a question: his answer stands, and the row offers the two
    # exits — the apply button that was always there, and the refusal that was not
    expect(card.locator(".answer-input")).to_have_count(0)
    expect(card.get_by_role("button", name="approve & apply")).to_have_count(1)
    expect(card.locator("[data-dismiss-patch]")).to_have_count(1)


def test_dismissing_the_patch_clears_the_band_and_records_the_refusal(ui, ui_page):
    """The exit that makes the band usable: several of the rows that qualify are deliberate
    refusals ("keep it high — re-measure later"), and his intent is never read out of the
    answer TEXT. So the refusal is a recorded act — and it must not rewrite his words."""
    answer = _answered(ui, "q-dismiss", "Raise the turn budget to 600?",
                       answer="keep it high — re-measure later", config_patch_applied=False)

    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="Raise the turn budget to 600")
    card.locator("[data-dismiss-patch]").click()
    expect(ui_page.locator("#toast")).to_contain_text("will not be applied")
    expect(ui_page.locator(HEADS, has_text="Unapplied")).to_have_count(0)

    filed = json.loads(answer.read_text(encoding="utf-8"))
    assert filed["config_patch_dismissed"] is True, filed
    assert filed["config_patch_applied"] is False, (
        f"a dismissed patch is not an applied one: {filed}")
    assert filed["text"] == "keep it high — re-measure later", (
        f"the dismissal records what became of the PATCH, never his words: {filed}")


def test_an_answered_record_with_no_patch_verdict_stays_in_settled(ui, ui_page):
    """The measured exclusion, and the reason the predicate is strict. Of this instance's 159
    patch-carrying answered records, 52 carry no verdict field at all — every one of them
    consumed before the field existed. Absent means nobody ruled, so the band must not re-open
    the whole settled history, exactly as the unproven band refuses to."""
    _answered(ui, "q-prefield", "Raise the turn budget to 600?")

    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    expect(ui_page.locator(HEADS, has_text="Settled")).to_have_count(1)
    expect(ui_page.locator(HEADS, has_text="Unapplied")).to_have_count(0)


def test_an_applied_patch_is_not_in_the_band(ui, ui_page):
    """The other control: the patch IS live, so there is nothing owed and nothing to dismiss."""
    _answered(ui, "q-applied", "Raise the turn budget to 600?", config_patch_applied=True)

    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    # The PRESENT heading first: an absence asserted against a page that has not rendered yet
    # passes with the defect in place (docs/testing.md). Here the next line would still have
    # caught it, so this is the convention practised rather than a defect repaired.
    expect(ui_page.locator(HEADS, has_text="Settled")).to_have_count(1)
    expect(ui_page.locator(HEADS, has_text="Unapplied")).to_have_count(0)
    card = ui_page.locator(".question-item", has_text="Raise the turn budget to 600")
    expect(card.locator("[data-dismiss-patch]")).to_have_count(0)
