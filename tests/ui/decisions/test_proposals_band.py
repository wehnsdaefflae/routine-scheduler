"""A question whose asking run is over and which holds nothing up is a PROPOSAL: a group of its own,
below what waits, with nothing on it that says it is late (components/decisions/taxonomy.js)."""

from playwright.sync_api import expect

from ui_helpers import answer_waiting

CAPTION = "considered ideas, decide when you like"
HEADS = ".q-group-head"


def test_a_standing_proposal_gets_its_own_group_under_the_ones_that_wait(ui, ui_page):
    """Three items, three groups, in order of urgency: a parked run's question, one whose run is
    still going, and the proposal last, under a caption that promises no reader."""
    # 1. blocking: a parked run, and the NEWEST one, or the record has no live run behind it
    ui.seed_run("uir", "20260715-110000", "waiting_user",
                question={"qid": "q-blk", "question": "Overwrite the export?", "options": [],
                          "default": "keep both", "asked": "20260715-110000"})
    ui.seed_question("uir", "q-blk", "Overwrite the export?", mode="blocking",
                     default="keep both", asked="20260715-110000")
    # 2. deferred with a LIVE run behind it — a consumer really is coming
    ui.seed_run("uir", "20260715-100000", "running")
    ui.seed_question("uir", "q-live", "Which exporter next?", asked="20260715-100000")
    # 3. a standing proposal: the filing run is over, so nobody is waiting
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-prop", "Rename the two ladder keys?", asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(3)
    expect(heads.nth(0)).to_contain_text("Blocking")
    expect(heads.nth(1)).to_contain_text("Closing")
    # the group, its noun and the operator's own caption — last, under both that wait
    expect(heads.nth(2)).to_contain_text("Proposals")
    expect(heads.nth(2)).to_contain_text(CAPTION)
    # and the item under it is the proposal, not the live-run ask
    expect(ui_page.locator(".question-item", has_text="ladder keys")).to_be_visible()


def test_the_proposals_group_renders_above_settled(ui, ui_page):
    """A proposal is still OPEN, so it stays on the main view; what was answered is in the view the
    page links to."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-prop", "Rename the two ladder keys?", asked="20260714-070000")
    ui.seed_question("uir", "q-done", "Already decided?", asked="20260714-070000")
    answer_waiting(ui, "q-done")

    ui_page.goto(f"{ui.url}/#/questions")
    heads = ui_page.locator(HEADS)
    expect(heads).to_have_count(1)
    expect(heads.nth(0)).to_contain_text("Proposals")
    ui_page.locator(".q-history-link").click()
    expect(heads).to_have_count(1)
    expect(heads.nth(0)).to_contain_text("Settled")


def test_a_proposal_card_shows_no_urgency_affordance(ui, ui_page):
    """A proposal three weeks old is not late, so its card has a filing date and neither an expiry
    nor an age that counts up."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-prop", "Rename the two ladder keys?", asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="ladder keys")
    expect(card).to_be_visible()
    expect(card.locator(".chip", has_text="expiring")).to_have_count(0)
    expect(card.locator("[data-when]")).to_have_count(0)      # nothing the ticker ages
    expect(card.locator(".when .rel")).to_have_count(0)
    expect(card).to_contain_text("filed")                      # the flat date, not an age
    expect(card).not_to_contain_text("ago")
    # the count is NOT the console's coral "someone is waiting" colour
    expect(ui_page.locator(f"{HEADS} .q-group-count.settled")).to_have_count(1)


def test_a_waiting_deferred_card_still_shows_its_age(ui, ui_page):
    """The control for the proposal's card: a question whose run is alive keeps its age."""
    ui.seed_run("uir", "20260715-100000", "running")
    ui.seed_question("uir", "q-live", "Which exporter next?", asked="20260715-100000")

    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="exporter")
    expect(card).to_contain_text("ago")
    expect(card.locator("[data-when]")).to_have_count(1)


def test_the_predicate_is_derived_from_the_payload_the_api_already_sends(ui, ui_page):
    """`waitsOnYou` and `kindOf` asked directly, for rows the page cannot easily seed: a
    conversation or a detached task reads its answer when it resumes, so its question is never a
    proposal."""
    ui_page.goto(f"{ui.url}/#/questions")
    verdicts = ui_page.evaluate(
        "async () => {"
        " const m = await import('/static/components/decisions/taxonomy.js');"
        " const w = m.waitsOnYou;"
        " return {"
        "  blocking: w({ mode: 'blocking' }),"
        "  meta: w({ mode: 'deferred', meta: true }),"
        "  conversation: w({ mode: 'deferred', conversation: true, run_state: 'finished' }),"
        "  background: w({ mode: 'deferred', background: true, run_state: 'finished' }),"
        "  live_run: w({ mode: 'deferred', run_state: 'running' }),"
        "  waiting_run: w({ mode: 'deferred', run_state: 'waiting_user' }),"
        "  ended_run: w({ mode: 'deferred', run_state: 'finished' }),"
        "  no_run_at_all: w({ mode: 'deferred' }),"
        "  kind_of_proposal: m.kindOf({ mode: 'deferred', run_state: 'failed' }),"
        "  kind_of_closing: m.kindOf({ mode: 'deferred', run_state: 'running' }),"
        # the class decides, so work that is blocked stays blocking after its run ended
        "  kind_of_blocked_work: m.kindOf({ mode: 'deferred', class: 'blocking',"
        "                                   run_state: 'finished' }) }; }")
    assert verdicts == {
        "blocking": True, "meta": True, "conversation": True, "background": True,
        "live_run": True, "waiting_run": True,
        "ended_run": False,          # the filing run is over — nobody is waiting
        "no_run_at_all": False,      # the run dir is gone; there is no consumer to name
        "kind_of_proposal": "proposal", "kind_of_closing": "closing",
        "kind_of_blocked_work": "blocking"}


def test_proposals_have_their_own_filter_chip(ui, ui_page):
    """Filterable like every other group, and not counted into Closing, which keeps that count
    honest."""
    ui.seed_run("uir", "20260715-100000", "running")
    ui.seed_question("uir", "q-live", "Which exporter next?", asked="20260715-100000")
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-prop", "Rename the two ladder keys?", asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.get_by_label("Filter and sort decisions").click()   # the chips ride the menu
    expect(ui_page.get_by_role("button", name="Closing 1")).to_be_visible()
    chip = ui_page.get_by_role("button", name="Proposals 1")
    expect(chip).to_be_visible()
    chip.click()
    expect(ui_page.locator(".question-item")).to_have_count(1)
    expect(ui_page.locator(".question-item")).to_contain_text("ladder keys")
