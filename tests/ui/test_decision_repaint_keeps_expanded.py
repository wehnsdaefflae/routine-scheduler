"""A bus repaint carrying the SAME list must not fire, so what the operator had open stays open: the Decisions page replaces every card on each repaint, the store refetched on every non-LLM bus event, and its one deferral guard covers only a FOCUSED input — which a `read all` button is not, so each unrelated run transition destroyed the expanded fold, the un-clamped body and the scroll position. These four tests pin both directions, because a guard that simply stopped live refresh would pass the first one alone.
"""

import re

from playwright.sync_api import expect

#: Long enough to overflow the body's twelve-line clamp at any plausible viewport.
LONG = "A merge queue for main\n\n" + "\n\n".join(
    f"Claim {n}: the same sentence repeated so the rendered body is unmistakably taller than "
    f"twelve lines of prose, which is what the clamp is measured against." for n in range(1, 9))

READALL = "[data-question-readall]"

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


def test_an_expanded_body_survives_an_unrelated_bus_event(ui, ui_page):
    """The operator's own symptom, driven in a real browser: expand a long decision, let the
    daemon tick, and the body must still be expanded."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-stay-open", LONG, asked="20260714-070000")

    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item", has_text="A merge queue for main")
    expect(card).to_have_count(1)
    toggle = card.locator(READALL)
    expect(toggle).to_have_text("read all")
    toggle.click()
    expect(toggle).to_have_text("collapse")

    # two ticks across the store's own 3 s window: the leading read and the trailing one
    ui_page.evaluate(BUS_TICK)
    ui_page.wait_for_timeout(1200)
    ui_page.evaluate(BUS_TICK)
    ui_page.wait_for_timeout(4000)

    card = ui_page.locator(".question-item", has_text="A merge queue for main")
    expect(card).to_have_count(1)
    expect(card.locator(READALL)).to_have_text("collapse")
    expect(card.locator(".q-text.q-clamped")).to_have_count(0)
    assert card.locator(".q-text").evaluate("n => n.scrollHeight <= n.clientHeight + 1")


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
    `read all` BUTTON click flushes that deferral onto the card just expanded.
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
