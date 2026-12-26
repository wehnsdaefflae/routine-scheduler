"""Rewinding a finished run to an earlier turn, and what the page offers after it."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from ui_helpers import (
    RUN_MENU,
    open_menu,
    until,
)


def test_run_view_rewind_button_reopens_terminal_run(ui, ui_page):
    """An ended run that derailed late is re-opened at a chosen turn: the control asks which, and a
    live run does not offer it (D69)."""
    import json as _json

    ui.seed_run("uir", "20260715-070000", "failed", summary="died on overflow")

    posted = {}

    def handle(route):
        posted["body"] = _json.loads(route.request.post_data or "{}")
        route.fulfill(status=200, content_type="application/json",
                      body=_json.dumps({"ok": True, "run_id": "uir:20260715-070000",
                                        "kept_through_turn": posted["body"].get("turn"),
                                        "kept_events": 3, "dropped_events": 4,
                                        "archive": "rewind-x.jsonl"}))
    ui_page.route("**/api/runs/uir:20260715-070000/rewind", handle)

    ui_page.goto(f"{ui.url}/#/run/uir:20260715-070000")
    open_menu(ui_page, RUN_MENU)       # rewind rides the run's ⋯ menu
    rewind = ui_page.get_by_role("button", name="⟲ rewind")
    expect(rewind).to_be_visible()   # terminal run → the control is offered
    rewind.click()
    dlg = ui_page.locator(".modal-overlay .panel")
    expect(dlg).to_be_visible()
    dlg.locator("input").fill("2")
    dlg.get_by_role("button", name="ok", exact=True).click()
    # the POST carried the entered turn — the button→prompt→endpoint wiring, end to end.
    # (The success toast is transient: setTimeout(remount, 800) tears the view down and clears
    # it, so asserting its visibility races the remount — the POST body is the real contract.)
    until(lambda: posted, what="the rewind", page=ui_page)
    assert posted.get("body") == {"turn": 2}, posted


def test_rewind_comes_back_to_life_after_a_refused_rewind(ui, ui_page):
    """The second failure mode the helper's docstring names, which ⟲ rewind had: it re-enabled
    ONLY inside its `catch`. A rewind the server refuses must leave the operator able to try
    another turn number — and on the success path the page remounts, so the button goes with it.
    """
    ui.seed_run("uirw", "20260716-091500", "failed", summary="died on overflow")
    ui_page.route("**/api/runs/uirw:20260716-091500/rewind",
                  lambda route: route.fulfill(
                      status=409, content_type="application/json",
                      body=json.dumps({"detail": "turn 9 is past the transcript"})))

    ui_page.goto(f"{ui.url}/#/run/uirw:20260716-091500")
    open_menu(ui_page, RUN_MENU)       # rewind and undo ride the run's ⋯ menu
    rewind = ui_page.get_by_role("button", name="⟲ rewind")
    expect(rewind).to_be_visible()
    rewind.click()
    ui_page.get_by_placeholder("turn number").fill("9")
    ui_page.get_by_role("button", name="OK").click()
    expect(rewind).to_be_enabled()
    # And the keyboard reader is not dropped: the dialog hands focus back to its opener on
    # close, the button is disabled a moment later (so it loses it), and only `act`'s `finally`
    # gives it back. The hand-rolled version re-enabled in its `catch` and left focus on <body>.
    expect(rewind).to_be_focused()


def test_a_terminal_run_offers_undo_beside_rewind(ui, ui_page):
    """Undo stands with rewind: a live run has committed nothing yet, so there is nothing to
    revert."""
    ui.seed_run("uiu", "20260716-093000", "finished", summary="wrote a report")

    ui_page.goto(f"{ui.url}/#/run/uiu:20260716-093000")
    open_menu(ui_page, RUN_MENU)       # rewind and undo ride the run's ⋯ menu
    expect(ui_page.get_by_role("button", name="⤺ undo")).to_be_visible()
    expect(ui_page.get_by_role("button", name="⟲ rewind")).to_be_visible()


def test_undo_shows_the_servers_own_refusal_instead_of_a_grey_button(ui, ui_page):
    """A refused undo says the server's reason, which a person can act on where a disabled button
    could not say it, and asks for no confirmation."""
    ui.seed_run("uiu", "20260716-094000", "finished", summary="")
    ui_page.route("**/api/runs/uiu:20260716-094000/undo",
                  lambda route: route.fulfill(
                      status=200, content_type="application/json",
                      body='{"ok": false, "why": "a later commit has touched the same files: '
                           'a1b2c3d (operator: fix the recipe by hand)", "paths": [], '
                           '"commits": [], "protected": [], "blocked_by": []}'))

    ui_page.goto(f"{ui.url}/#/run/uiu:20260716-094000")
    open_menu(ui_page, RUN_MENU)       # rewind and undo ride the run's ⋯ menu
    undo = ui_page.get_by_role("button", name="⤺ undo")
    expect(undo).to_be_visible()
    undo.click()
    expect(ui_page.locator("#toast:not([hidden])")).to_contain_text(
        "a later commit has touched the same files")
    expect(ui_page.locator(".modal-overlay")).to_have_count(0)   # nothing was asked to confirm
    expect(undo).to_be_enabled()


def test_undo_names_the_files_and_the_kept_state_before_it_asks(ui, ui_page):
    """A confirmation that does not say WHAT it reverts is not a confirmation. The dialog names
    the files, the commit count, and that state/ is left alone — which is the bound a person
    most needs to see before pressing it.
    """
    ui.seed_run("uiu", "20260716-095000", "finished", summary="")
    ui_page.route("**/api/runs/uiu:20260716-095000/undo",
                  lambda route: route.fulfill(
                      status=200, content_type="application/json",
                      body='{"ok": true, "why": "would revert 2 file(s)", '
                           '"paths": ["artifacts/report.md", "main.md"], '
                           '"commits": ["aaa", "bbb"], "protected": ["state/plan.md"], '
                           '"blocked_by": []}'))

    ui_page.goto(f"{ui.url}/#/run/uiu:20260716-095000")
    open_menu(ui_page, RUN_MENU)       # rewind and undo ride the run's ⋯ menu
    ui_page.get_by_role("button", name="⤺ undo").click()
    panel = ui_page.locator(".modal-overlay .panel")
    expect(panel).to_have_count(1)
    expect(panel).to_contain_text("artifacts/report.md, main.md")
    expect(panel).to_contain_text("2 commit(s)")
    expect(panel).to_contain_text("leaves 1 state/ file(s) exactly as they are")
    expect(panel).to_contain_text("itself undoable")
