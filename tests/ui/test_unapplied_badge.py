"""The rail's decisions badge counts an UNAPPLIED patch — a decision you answered whose change
never landed is waiting on you, and the badge says so (D322). The Decisions page has held the
Unapplied band since it shipped, but the rail's count did not: the badge read "you answered, so
it is off your plate" about rows that were squarely back on it. The operator ruled that the band
belongs in the count and accepted the jump that follows — his live badge rises by the answered
patch-carrying rows reading `config_patch_applied: false`. The boundary he drew in the same
ruling is tested here too: Unproven stays OUT, because an answered decision whose work has not
been shown to have landed is on the page, not in the rail's count.
"""

import json

from playwright.sync_api import expect

PATCH = {"budgets": {"max_turns": 600}}
QUESTION = "Raise the turn budget to 600?"

_SPEC = {"a: ship it": {"predicate": "release_names_item", "reads": "state/shipped.jsonl",
                        "category": "routine_act"}}


def _answered(ui, qid, question=QUESTION, answer="Ok", extra=None, **verdict):
    """One answered deferred question, as the engine and the answer POST leave it: the record in
    `questions/pending`, the operator's words in `inbox/`."""
    ui.seed_question("uir", qid, question, extra=extra or {"config_patch": PATCH})
    inbox = ui.routine_dir("uir") / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / f"answer-{qid}.json").write_text(
        json.dumps({"qid": qid, "text": answer, "source": "web", "ts": "t", **verdict}),
        encoding="utf-8")


def test_an_unapplied_patch_is_counted_by_the_rails_decisions_badge(ui, ui_page):
    """The whole point of the item. The count is read on a page that is NOT the Decisions page,
    because the rail is what carries the state to someone who has no reason to open that tab."""
    _answered(ui, "q-unapplied-badge", config_patch_applied=False)

    ui_page.goto(f"{ui.url}/#/routines")

    badge = ui_page.locator("#q-badge")
    expect(badge).to_have_count(1)
    expect(badge).to_have_text("1")
    expect(badge).to_have_attribute("title", "1 waiting on you")


def test_an_applied_patch_is_not_counted(ui, ui_page):
    """The control that keeps the count honest: the change IS live, so nothing is owed. Without
    the strict `=== false` reading this is where a loose predicate shows up."""
    _answered(ui, "q-applied-badge", config_patch_applied=True)

    ui_page.goto(f"{ui.url}/#/routines")

    badge = ui_page.locator("#q-badge")
    expect(badge).to_have_count(1)
    expect(badge).to_be_hidden()


def test_an_unproven_decision_is_not_counted(ui, ui_page):
    """The decided boundary. An answered decision whose work has not been shown to have landed
    is the page's Unproven band and nothing else: the operator declined to put it in the rail,
    so a badge that counted it would be reporting a state he refused."""
    ui.seed_run("uir", "20260714-070000", "finished")
    _answered(ui, "q-unproven-badge", question="Ship the ladder rename?",
              answer="a: ship it",
              extra={"proof": {"a: ship it": {**_SPEC["a: ship it"], "state": "in_progress"}}})

    ui_page.goto(f"{ui.url}/#/routines")

    badge = ui_page.locator("#q-badge")
    expect(badge).to_have_count(1)
    expect(badge).to_be_hidden()


def test_a_dismissed_patch_is_not_counted(ui, ui_page):
    """The band's own exit has to clear the count as well, or the number he cannot get to zero
    is the number he stops reading."""
    _answered(ui, "q-dismissed-badge", answer="keep it high — re-measure later",
              config_patch_applied=False, config_patch_dismissed=True)

    ui_page.goto(f"{ui.url}/#/routines")

    badge = ui_page.locator("#q-badge")
    expect(badge).to_have_count(1)
    expect(badge).to_be_hidden()
