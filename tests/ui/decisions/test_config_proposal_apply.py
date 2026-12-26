"""Where `approve & apply` lands and what the asking run is told of it: on the target the engine
resolved, never on whoever asked, and answering a card is not applying it."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conversation_page import set_status
from rsched.core.paths import atomic_write_json, read_json, read_yaml
from ui_helpers import round_trip, start_conversation, stored_config, until

QID = "q-20260914-070000-1"


def _card(ui, page, question: str, patch: dict, **extra):
    """The open card of a proposal the routine `uir` filed."""
    ui.seed_question("uir", QID, question, extra={"config_patch": patch, **extra})
    page.goto(f"{ui.url}/#/questions")
    card = page.locator(".question-item", has_text=question).first
    expect(card).to_be_visible()
    return card


def _apply(card) -> None:
    card.get_by_role("button", name="approve & apply").click()
    expect(card).to_contain_text("applied")


def _answer(card, text: str) -> None:
    """Answer in the card's own box; the name is matched exactly, because the band beside it has a
    button of its own."""
    card.locator("textarea.answer-input").fill(text)
    card.get_by_role("button", name="answer", exact=True).click()


def _turns(ui, slug: str = "uir") -> int | None:
    return stored_config(ui, slug).get("budgets", {}).get("max_turns")


def test_a_patch_for_another_routine_applies_to_that_routine(ui, ui_page, make_routine):
    """The card names the routine it would change and the PATCH goes there: sent to the asker, it
    would rewrite the asker's config and report success."""
    make_routine(slug="target")
    card = _card(ui, ui_page, "Raise target's turn budget to 90?",
                 {"budgets": {"max_turns": 90}}, config_target="target")
    expect(card).to_contain_text("proposed config change for target")
    _apply(card)
    until(lambda: _turns(ui, "target") == 90, what="the target's patch")
    assert _turns(ui) != 90


def test_a_conversations_patch_for_a_routine_applies_to_that_routine(ui, ui_page):
    """A conversation's proposal may name a routine: the band calls it one and patches it in the
    routines home, not under the conversation's name."""
    _slug, home = start_conversation(ui, ui_page, "Tidy the uir routine's budget.")
    atomic_write_json(home / "questions" / "pending" / f"{QID}.json", {
        "qid": QID, "question": "Raise uir's turn budget to 77?",
        "mode": "deferred", "type": "text", "options": [], "default": "",
        "asked": "20260930-070000", "config_patch": {"budgets": {"max_turns": 77}},
        "config_target": "uir"})
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="Raise uir's turn budget").first
    expect(card).to_contain_text("proposed config change for uir")
    expect(card).to_contain_text("routine's behalf")
    _apply(card)
    until(lambda: _turns(ui) == 77, what="the routine patch")


#: A proposal for the instance itself: (the question, its patch, how the card names the target, the
#: value it writes into config.yaml, read back).
INSTANCE = {
    "a model row": (
        "Widen that model's output window?", {"model_row": {"name": "m", "max_tokens": 8192}},
        'model catalog row "m"', lambda cfg: cfg["models"]["m"].get("max_tokens") == 8192),
    "a server setting": (
        "Point the system model at the catalog entry m?", {"server": {"compaction_model": "m"}},
        "proposed instance config change", lambda cfg: cfg.get("compaction_model") == "m"),
}


@pytest.mark.parametrize("name", INSTANCE)
def test_a_patch_for_the_instance_lands_in_its_config_alone(ui, ui_page, name):
    """The card says where the change goes, only the proposed leaf moves in the instance's
    config.yaml, and the asking routine's own config is untouched."""
    question, patch, says, applied = INSTANCE[name]
    asker = (ui.routine_dir("uir") / "routine.yaml").read_bytes()
    card = _card(ui, ui_page, question, patch)
    expect(card).to_contain_text(says)
    _apply(card)
    until(lambda: applied(read_yaml(ui.tmp / "config.yaml")), what="the instance patch")
    expect(card).to_contain_text("approved & applied the proposed config change")
    assert read_yaml(ui.tmp / "config.yaml")["models"]["m"]["endpoint"] == "dummy"
    assert (ui.routine_dir("uir") / "routine.yaml").read_bytes() == asker


def test_answering_keeps_the_proposal_and_applying_it_later_corrects_the_record(ui, ui_page):
    """Answering never applies the patch: the settled card says so and keeps the one control that
    does, and the record the asking run reads turns from NOT applied to applied when it is pressed,
    with the operator's own words kept."""
    card = _card(ui, ui_page, "Raise the turn budget to 600?", {"budgets": {"max_turns": 600}})
    expect(card.get_by_role("button", name="approve & apply")).to_be_visible()
    _answer(card, "Ok")
    expect(card).to_contain_text("answered")
    expect(card).to_contain_text("NOT applied")
    expect(card).to_contain_text("budgets")
    record = ui.routine_dir("uir") / "inbox" / f"answer-{QID}.json"
    until(record.is_file, what="the answer file")
    assert read_json(record)["config_patch_applied"] is False

    card.get_by_role("button", name="approve & apply").click()
    expect(card).to_contain_text("the config change was applied")
    expect(card).not_to_contain_text("NOT applied")
    until(lambda: _turns(ui) == 600, what="the patch applied after answering")
    until(lambda: read_json(record).get("config_patch_applied") is True,
          what="the record corrected for the asking run")
    filed = read_json(record)
    assert filed["text"] == "Ok", filed
    assert "NOT applied" not in filed.get("config_patch_note", ""), filed


def test_a_question_without_a_proposal_settles_without_an_apply_control(ui, ui_page):
    """The other direction: keeping the control is for cards that carry a change, and an ordinary
    one is over once it is answered."""
    ui.seed_question("uir", QID, "Which colour?")
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="Which colour").first
    _answer(card, "green")
    expect(card).to_contain_text("answered")
    expect(card.get_by_role("button", name="approve & apply")).to_have_count(0)


def test_a_card_whose_target_is_gone_offers_no_button_and_says_why(ui, ui_page):
    """The target may have been deleted since the question was asked. A button whose PATCH can only
    fail invites click after click, so the band says what happened and still shows the patch."""
    card = _card(ui, ui_page, "Bind a rule to the deleted routine?", {"rules": ["ask-policy"]},
                 config_target="long-gone")
    expect(card).to_contain_text("no longer holds")
    expect(card.get_by_role("button", name="approve & apply")).to_have_count(0)
    expect(card).to_contain_text("ask-policy")
    _answer(card, "Leave it.")
    expect(card).to_contain_text("NOT applied")
    expect(card).not_to_contain_text("approve it here")


def test_the_run_page_applies_the_change_the_waiting_run_proposes(ui, ui_page):
    """The pinned question of a parked run is read there, away from the Decisions page. The run goes
    on stating its question in every state event, and one that says nothing new leaves the panel
    alone: painted anew, the applied change would stand there as still to be approved."""
    question = {"qid": QID, "question": "Raise the turn budget to 90?", "mode": "blocking",
                "type": "question", "options": [], "asked": "20260914-070000", "routine": "uir",
                "config_patch": {"budgets": {"max_turns": 90}}}
    ui.seed_question("uir", QID, question["question"], mode="blocking",
                     extra={"config_patch": question["config_patch"]})
    run_dir = ui.seed_run("uir", "20260914-070000", "waiting_user", question=question)
    frames: list[str] = []
    ui_page.on("websocket", lambda ws: ws.on("framereceived", lambda f: frames.append(str(f))))
    ui_page.goto(f"{ui.url}/#/run/uir:20260914-070000")
    panel = ui_page.locator(".panel", has_text=question["question"])
    expect(panel).to_contain_text("answering never applies it")
    panel.get_by_role("button", name="approve & apply").click()
    expect(panel).to_contain_text("the config change was applied")
    until(lambda: _turns(ui) == 90, what="the patch applied from the run page")

    set_status(run_dir, phase="second-look")
    until(lambda: any("second-look" in f for f in frames), what="the run's next state event",
          page=ui_page)
    round_trip(ui_page)
    expect(panel).to_contain_text("the config change was applied")
    expect(panel.get_by_role("button", name="approve & apply")).to_have_count(0)
