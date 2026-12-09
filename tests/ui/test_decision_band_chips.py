"""A band that WAITS on the operator is filterable from the toolbar (F984). The three
answered-but-still-yours bands each had a filter chip permanently reading `· 0` and disabled for
every row it contained: `syncToolbar` counted `!disposed(q)` alone, and every row in Undelivered
and Unapplied is `answered` by construction, so the taxonomy said the operator was waited on
while the toolbar said there was nothing there — the band rendered in the priority sort and could
not be filtered to. The count now reads `GROUPS`' own `waits` flag
(`questions-taxonomy.counted`), the one place that already decides whether a band waits on a
person; Unproven and Settled carry `waits: false`, so an answered row that merely lacks a proof
stays OUT of the counts, which is the boundary the operator chose for the header badge too when
he declined Unproven there.
"""

import json

import yaml
from playwright.sync_api import expect

PATCH = {"budgets": {"max_turns": 600}}
FILTER = "Filter and sort decisions"   # the toolbar's menu (components/moremenu.js)
_SPEC = {"a: ship it": {"predicate": "release_names_item", "reads": "state/shipped.jsonl",
                        "category": "routine_act", "state": "in_progress"}}


def _answer(ui, qid, text="Ok", **verdict):
    inbox = ui.routine_dir("uir") / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / f"answer-{qid}.json").write_text(
        json.dumps({"qid": qid, "text": text, "source": "web", "ts": "t", **verdict}),
        encoding="utf-8")


def _unapplied(ui, qid, question):
    ui.seed_question("uir", qid, question, extra={"config_patch": PATCH})
    _answer(ui, qid, config_patch_applied=False)


def _undelivered(ui, qid, question):
    """Answered, and no run will ever read it: the routine has no clock and its run finished."""
    path = ui.routine_dir("uir") / "routine.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["schedule"]["cron"] = ""
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", qid, question, asked="20260714-070000")
    _answer(ui, qid, text="weekly")


def test_the_unapplied_band_is_counted_and_filterable(ui, ui_page):
    """The defect, where he met it: 37 rows of his qualify, the band renders, and its chip
    offered nothing. A chip whose band has members is enabled and filters to them."""
    _unapplied(ui, "q-chip-unapplied", "Raise the turn budget to 600?")

    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".q-group-head", has_text="Unapplied")).to_have_count(1)
    ui_page.get_by_label(FILTER).click()
    chip = ui_page.get_by_role("button", name="Unapplied 1")
    expect(chip).to_be_visible()
    expect(chip).to_be_enabled()
    expect(ui_page.get_by_role("button", name="All 1")).to_be_visible()

    chip.click()
    # the card first: an absence asserted on a page that has not rendered is free
    expect(ui_page.locator(".question-item", has_text="Raise the turn budget to 600")
           ).to_have_count(1)
    expect(ui_page.locator(".empty")).to_have_count(0)


def test_the_undelivered_band_is_counted_and_filterable(ui, ui_page):
    """The same defect in the other `waits: true` answered band — one derivation, both fixed."""
    _undelivered(ui, "q-chip-undeliv", "How often should the sweep run?")

    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".q-group-head", has_text="Undelivered")).to_have_count(1)
    ui_page.get_by_label(FILTER).click()
    chip = ui_page.get_by_role("button", name="Undelivered 1")
    expect(chip).to_be_enabled()
    expect(ui_page.get_by_role("button", name="All 1")).to_be_visible()

    chip.click()
    expect(ui_page.locator(".question-item", has_text="How often should the sweep run?")
           ).to_have_count(1)


def test_an_unproven_row_is_not_counted_among_what_waits(ui, ui_page):
    """The decided boundary, in the direction that keeps the fix honest. Unproven carries
    `waits: false`: he answered, and nothing yet shows the work landed, which is not a thing
    waiting on HIM. So its chip stays at zero and `All` does not count it — he declined adding
    Unproven to the header badge for the same reason."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-chip-unproven", "Ship the ladder rename?",
                     options=list(_SPEC), asked="20260714-070000", extra={"proof": _SPEC})
    _answer(ui, "q-chip-unproven", text="a: ship it")

    ui_page.goto(f"{ui.url}/#/questions")
    # it is history: counted beside the way to the answered view, not among what waits
    expect(ui_page.locator(".q-history-link")).to_contain_text("1 not shown to have landed yet")
    expect(ui_page.locator(".q-count")).to_have_text("Nothing waits on you.")
    ui_page.get_by_label(FILTER).click()
    expect(ui_page.get_by_role("button", name="Unproven 0")).to_have_count(0)   # hidden at 0
    expect(ui_page.get_by_role("button", name="All 0")).to_be_visible()
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    expect(ui_page.locator(".q-group-head", has_text="Unproven")).to_have_count(1)


def test_an_unapplied_row_is_not_told_that_nothing_waits(ui, ui_page):
    """The page's own "does anything need me?" note read the same `!disposed` predicate, so it
    announced "Nothing waits on you" above a band whose caption says the opposite. The absence is
    asserted only AFTER a positive fact about the loaded page — the band's own head — because
    `to_have_count(0)` is satisfied by a page that has not rendered yet: without that wait this
    test passed with the defect in place, measured by neutering the predicate and watching it
    stay green."""
    _unapplied(ui, "q-chip-note", "Raise the turn budget to 600?")

    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".q-group-head", has_text="Unapplied")).to_have_count(1)
    expect(ui_page.locator(".q-count")).not_to_contain_text("Nothing waits on you")
    expect(ui_page.locator(".q-count")).to_have_text("1 waits on you")
