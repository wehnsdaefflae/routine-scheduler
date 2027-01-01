"""A card offering a choice must recommend one option, and the engine refuses one that does not: a
card that only lists options hands the whole judgement to the reader (D345)."""

from __future__ import annotations

import pytest

from rsched.engine.actions.validate import validate_action
from rsched.engine.asks.grammar import ASK_RECOMMEND_FROM


def _ask(**fields) -> dict:
    return {"say": "s", "kind": "ask_user", **fields}


def _problems(**fields) -> list[str]:
    return [p for p in validate_action(_ask(**fields)) if "RECOMMEND" in p]


def test_a_card_with_options_and_no_recommendation_is_refused():
    """Two options and no recommendation is refused, and the refusal names the missing line rather
    than only objecting."""
    [problem] = _problems(question="Ship it or hold?", options=["ship", "hold"])
    assert "must RECOMMEND one" in problem
    assert "the line is missing" in problem
    assert "its single reason and the runner-up's cost" in problem


def test_the_refusal_names_the_one_field_the_line_is_read_in():
    """The line is read in `question` alone, so a refusal that only says "after the options"
    sends a run to write it where it is never seen, and the same refusal comes back."""
    [problem] = _problems(question="Ship it or hold?", options=["ship", "hold"])
    assert "missing from `question`" in problem
    assert "an option's label or a field of its own does not count" in problem


@pytest.mark.parametrize("fields", [
    {"options": ["ship — recommended: it is one step", "hold"]},        # in an option's label
    {"options": ["ship", "hold"], "recommend": "ship", "why": "one step"},   # in its own field
])
def test_a_recommendation_written_outside_the_question_is_not_one(fields):
    """An option carrying the recommendation gives one choice a caveat its siblings lack, and a
    field of its own reaches no card; both are refused, in the words that say where it goes."""
    [problem] = _problems(question="Ship it or hold?", **fields)
    assert "missing from `question`" in problem


def test_a_card_that_recommends_one_passes():
    """What the contract asks for is what passes — a run that writes the line is never blocked."""
    assert _problems(question="Ship it or hold? I recommend ship — holding costs a day.",
                     options=["ship", "hold"]) == []


def test_the_recommendation_may_be_written_in_the_cards_own_language():
    """A card is written in its reader's language and so is its recommendation; refusing a German
    one three times would fail the run on a card that said everything asked."""
    assert _problems(
        question="Suchen+ kostet 12,99 EUR im Monat. **Empfehlung: ziehen lassen** — die Lage "
                 "traegt den Abo-Preis nicht, und abonnieren bindet dich einen Monat.",
        options=["abonnieren", "ziehen lassen"]) == []


def test_both_german_forms_of_the_word_are_taken():
    """Each accepted stem is the word itself in some language, and both German forms are taken."""
    assert _problems(question="Empfohlen: warten — die Frist laeuft erst im Maerz ab.",
                     options=["jetzt", "warten"]) == []


def test_a_card_in_another_language_with_no_recommendation_is_still_refused():
    """What the stems buy is the reader's language, not a weaker rung: a German card that
    states no choice is as unanswerable as an English one."""
    [problem] = _problems(
        question="Suchen+ kostet 12,99 EUR im Monat. Beide Wohnungen liegen am Rand und sind "
                 "erst im Maerz frei.",
        options=["abonnieren", "ziehen lassen"])
    assert "must RECOMMEND one" in problem


@pytest.mark.parametrize("fields", [
    {"question": "Shall I proceed?"},                       # no options at all
    {"question": "Proceed?", "options": ["yes"]},           # one option is a confirmation
])
def test_a_card_with_nothing_to_choose_between_is_untouched(fields):
    """There is nothing to recommend BETWEEN below two options, and a question with none is not a
    pick-one at all — refusing those would make the engine demand a judgement nobody asked for."""
    assert _problems(**fields) == []
    assert ASK_RECOMMEND_FROM == 2


def test_each_entry_of_a_batch_is_held_to_it_and_says_which():
    """A batch files one card per entry, so an unrecommended entry is as unanswerable as an
    unrecommended single ask, and the refusal names the entry."""
    problems = _problems(questions=[
        {"question": "Keep Tuesday? I recommend keep — dropping loses the slot.",
         "options": ["keep", "drop"]},
        {"question": "Which folder?", "options": ["a", "b", "c"]}])
    assert len(problems) == 1
    assert problems[0].startswith("kind=ask_user questions[1]:")
    assert "a card with 3 options" in problems[0]


def test_the_per_turn_contract_and_the_refusal_say_the_same_thing():
    """A run told only "always recommend" cannot know a card will BOUNCE, and a refusal the
    contract does not describe reads as an engine defect. The bullet every turn carries says it
    is refused, in the same words."""
    from rsched.engine.actions.schema import kindprose

    [bullet] = [text for kinds, text in kindprose.KIND_PROSE if "ask_user" in kinds]
    assert "RECOMMEND one" in bullet
    assert "REFUSED" in bullet
    assert "runner-up's cost" in bullet
