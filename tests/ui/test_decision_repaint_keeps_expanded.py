"""A bus repaint carrying the SAME list must not fire, so what the operator had open stays open: the Decisions page replaces every card on each repaint, the store refetched on every non-LLM bus event, and its one deferral guard covers only a FOCUSED input — which an opened fold is not, so each unrelated run transition destroyed the expanded fold and the scroll position. These four tests pin both directions, because a guard that simply stopped live refresh would pass the first one alone.
"""

import json
import re

from playwright.sync_api import expect

#: A settled receipt folds this body behind its first line; opening the fold is the state at stake.
LONG = "A merge queue for main\n\n" + "\n\n".join(
    f"Claim {n}: a sentence the fold keeps out of sight until it is opened." for n in range(1, 9))

#: An event the daemon emits constantly while runs work, and which cannot touch a decision.
BUS_TICK = """
  window.dispatchEvent(new CustomEvent("rsched-bus", { detail: {
    event: "run_finished", run_id: "uir:20260714-070000", state: "finished" } }));
"""

#: Count the broadcasts a fresh subscriber receives, so the mechanism is read directly rather
#: than inferred from what survived a repaint.
WATCH = """
  async (which) => {
    const store = await import("/static/questions-store.js");
    window.__painted = 0;
    window.__un = store.subscribeQuestions(() => { window.__painted += 1; });
    if (which === "explicit") await store.loadQuestions().catch(() => {});
    return window.__painted;
  }
"""


def test_an_opened_receipt_survives_an_unrelated_bus_event(ui, ui_page):
    """The operator's own symptom, driven in a real browser: open a settled receipt's fold, let
    the daemon tick, and the fold must still be open."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-stay-open", LONG, asked="20260714-070000")
    inbox = ui.routine_dir("uir") / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "answer-q-stay-open.json").write_text(json.dumps(
        {"qid": "q-stay-open", "text": "ok", "source": "web", "ts": "t"}), encoding="utf-8")

    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item.answered", has_text="A merge queue for main")
    expect(card).to_have_count(1)
    card.locator("details.q-settled > summary").click()
    expect(card.locator("details.q-settled")).to_have_attribute("open", "")

    # two ticks across the store's own 3 s window: the leading read and the trailing one
    ui_page.evaluate(BUS_TICK)
    ui_page.wait_for_timeout(1200)
    ui_page.evaluate(BUS_TICK)
    ui_page.wait_for_timeout(4000)

    card = ui_page.locator(".question-item.answered", has_text="A merge queue for main")
    expect(card).to_have_count(1)
    expect(card.locator("details.q-settled")).to_have_attribute("open", "")
    expect(card.get_by_text("Claim 8")).to_be_visible()


def test_a_bus_event_that_changes_nothing_does_not_repaint(ui, ui_page):
    """The mechanism, read from the store itself: an identical list reaches no subscriber."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-identical", "Rename fau's two ladder keys?",
                     asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_have_count(1)
    ui_page.wait_for_timeout(3500)                 # the mount's reads and the window are out
    assert ui_page.evaluate(WATCH, "watch") == 0

    ui_page.evaluate(BUS_TICK)
    ui_page.wait_for_timeout(4000)
    assert ui_page.evaluate("() => window.__painted") == 0, (
        "a bus event carrying the same list still repainted every card")


def test_a_bus_event_that_does_change_the_list_still_repaints(ui, ui_page):
    """The direction a silenced store would also satisfy: a question that ARRIVES while the
    page is open must appear on it, so killing live refresh cannot pass. The blur is
    load-bearing — the page's own load ends in `focusAt(0)` on the first answer input and
    the view defers repaints while focus is on an INPUT in the list, which is also why a
    click on a card's fold flushes that deferral onto the card just opened.
    """
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-first", "Rename fau's two ladder keys?", asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_have_count(1)
    ui_page.wait_for_timeout(3500)

    ui.seed_question("uir", "q-second", "Hold the 800-line ceiling?", asked="20260714-080000")
    ui_page.evaluate("() => document.activeElement?.blur()")
    ui_page.evaluate(BUS_TICK)
    expect(ui_page.locator(".question-item")).to_have_count(2)
    expect(ui_page.locator(".question-item", has_text="Hold the 800-line ceiling?")).to_have_count(1)


def test_a_reader_that_asks_for_a_read_is_painted_even_when_nothing_moved(ui, ui_page):
    """Three subscribers paint their FIRST state from the broadcast and not from the snapshot
    their own load returns — the header badge only subscribes, and the notifier and the
    activity tile discard their return value. So the suppression covers the bus path alone: a
    surface mounting while the list is unchanged must still be painted, or it reads zero."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-explicit", "Rename fau's two ladder keys?",
                     asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_have_count(1)
    ui_page.wait_for_timeout(3500)

    assert ui_page.evaluate(WATCH, "explicit") >= 0        # the watcher is installed
    ui_page.wait_for_timeout(500)
    assert ui_page.evaluate("() => window.__painted") == 1, (
        "an explicit loadQuestions() did not reach a subscriber that had just mounted")

    # and the badge the operator reads is on the page with its count, not blank
    badge = ui_page.locator("#q-badge")
    expect(badge).to_have_count(1)
    expect(badge).to_have_text(re.compile(r"^\d+$"))
