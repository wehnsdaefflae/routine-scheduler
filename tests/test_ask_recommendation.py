"""D345: a card offering a CHOICE must recommend one, and the engine refuses one that does not —
the operator's words, *"Refuse a card with 2+ options and no recommendation, naming the missing
line"*. Prose had carried the order since 2026-12-13 and was measured not to move it: across 431
cards before the first-person ban and 106 after, first person in an option fell 57%→32% while the
median question GREW 1,172→1,602 chars and the share with no recommendation ROSE 75%→82%.
"""

from __future__ import annotations

import pytest

from rsched.engine.actions.actions import validate_action
from rsched.engine.asks.askfields import ASK_RECOMMEND_FROM


def _ask(**fields) -> dict:
    return {"say": "s", "kind": "ask_user", **fields}


def _problems(**fields) -> list[str]:
    return [p for p in validate_action(_ask(**fields)) if "RECOMMEND" in p]


def test_askfields_refuses_unrecommended_card():
    """The predicate D345's answer is conditional on: two options, no recommendation, refused —
    and the refusal NAMES the missing line rather than only objecting."""
    [problem] = _problems(question="Ship it or hold?", options=["ship", "hold"])
    assert "must RECOMMEND one" in problem
    assert "the line is missing" in problem
    assert "its single reason and the runner-up's cost" in problem


def test_a_card_that_recommends_one_passes():
    """What the contract asks for is what passes — a run that writes the line is never blocked."""
    assert _problems(question="Ship it or hold? I recommend ship — holding costs a day.",
                     options=["ship", "hold"]) == []


def test_the_recommendation_may_be_written_in_the_cards_own_language():
    """A card takes its READER's language and so does the line carrying the judgement.
    berlin-flat-hunt's 05:00 fire of 2026-12-20 died here: its card said "Empfehlung: ziehen
    lassen", was refused on attempts 2 and 3, exhausted the three schema attempts and failed
    the run. 24 of the fleet's 170 multi-option cards on record are German, from five
    routines."""
    assert _problems(
        question="Suchen+ kostet 12,99 EUR im Monat. **Empfehlung: ziehen lassen** — die Lage "
                 "traegt den Abo-Preis nicht, und abonnieren bindet dich einen Monat.",
        options=["abonnieren", "ziehen lassen"]) == []


def test_every_stem_is_a_language_the_fleet_writes_cards_in():
    """One stem per language, not a vocabulary of near-synonyms: the refusal names the exact
    line to write, which it can only do while each stem IS that word in some language."""
    from rsched.engine.asks.askfields import _RECOMMEND

    assert _RECOMMEND == ("recommend", "empfehl", "empfohlen")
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
    """Both doors, per the brief: a batch files one card per entry, so an unrecommended entry is
    as unanswerable as an unrecommended single ask — and the refusal names the entry."""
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
