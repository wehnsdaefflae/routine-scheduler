"""The questions store repaints its readers when the list CHANGED or when one of them asked, and
never on a bus event that changed nothing: a repaint replaces every card, and with them the fold
the operator had open and his place on the page (data/questions-store.js)."""

import json
import re

from playwright.sync_api import expect

from ui_helpers import bus_event, round_trip

LIST = re.compile(r"/api/questions(\?settled=\d+)?$")
PROPOSALS = re.compile(r"/api/pending-creations$")
WINDOW_MS = 3100      # the store's own cadence, passed on the page's clock

#: A settled receipt folds this body behind its first line; opening the fold is the state at stake.
LONG = "A merge queue for main\n\n" + "\n\n".join(
    f"Claim {n}: a sentence the fold keeps out of sight until it is opened." for n in range(1, 9))

#: Count what a fresh subscriber is painted with, once the reads of the mount are out.
WATCH = """async () => {
  const store = await import("/static/data/questions-store.js");
  await store.loadQuestions();
  window.__painted = 0;
  store.subscribeQuestions(() => { window.__painted += 1; });
}"""


def _tick(page) -> None:
    """What the daemon emits all the time while runs work."""
    bus_event(page, "run_finished", run_id="uir:20260714-070000", state="finished")


def _read_after(page, act) -> None:
    """Do `act` and wait until the list read it causes has been taken."""
    with page.expect_response(PROPOSALS), page.expect_response(LIST):
        act()
    round_trip(page)


def test_an_opened_receipt_survives_an_unrelated_bus_event(ui, ui_page):
    """The operator's own symptom: he opens a settled receipt, the daemon ticks, and the fold must
    still be open after both the leading and the trailing read of the store's window."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-stay-open", LONG, asked="20260714-070000")
    inbox = ui.routine_dir("uir") / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "answer-q-stay-open.json").write_text(json.dumps(
        {"qid": "q-stay-open", "text": "ok", "source": "web", "ts": "t"}), encoding="utf-8")

    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    card = ui_page.locator(".question-item.answered", has_text="A merge queue for main")
    expect(card).to_have_count(1)
    card.locator(":scope > summary.q-line").click()
    expect(card).to_have_attribute("open", "")

    _read_after(ui_page, lambda: _tick(ui_page))
    _tick(ui_page)                                        # inside the window: read at its end
    _read_after(ui_page, lambda: ui_page.clock.run_for(WINDOW_MS))

    expect(card).to_have_count(1)
    expect(card).to_have_attribute("open", "")
    expect(card.get_by_text("Claim 8")).to_be_visible()


def test_a_bus_event_that_changes_nothing_does_not_repaint(ui, ui_page):
    """The mechanism, read from the store itself: an identical list reaches no subscriber."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-identical", "Rename the two ladder keys?", asked="20260714-070000")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_have_count(1)
    ui_page.evaluate(WATCH)

    _read_after(ui_page, lambda: _tick(ui_page))
    assert ui_page.evaluate("() => window.__painted") == 0, (
        "a bus event carrying the same list still repainted every card")


def test_a_bus_event_that_does_change_the_list_still_repaints(ui, ui_page):
    """The direction a silenced store would also satisfy: a question that ARRIVES while the page is
    open must appear on it. The blur is load-bearing, because the page holds a repaint back while
    one of its boxes has the focus."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-first", "Rename the two ladder keys?", asked="20260714-070000")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_have_count(1)

    ui.seed_question("uir", "q-second", "Hold the 800-line ceiling?", asked="20260714-080000")
    ui_page.evaluate("() => document.activeElement?.blur()")
    _tick(ui_page)
    expect(ui_page.locator(".question-item")).to_have_count(2)
    expect(ui_page.locator(".question-item", has_text="Hold the 800-line ceiling?")).to_have_count(1)


def test_a_reader_that_asks_for_a_read_is_painted_even_when_nothing_moved(ui, ui_page):
    """Some surfaces paint their FIRST state from the broadcast and not from what their own load
    returns (the header badge only subscribes), so a surface that mounts while the list is
    unchanged must still be painted, or it reads zero."""
    ui.seed_run("uir", "20260714-070000", "finished")
    ui.seed_question("uir", "q-explicit", "Rename the two ladder keys?", asked="20260714-070000")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_have_count(1)
    ui_page.evaluate(WATCH)

    painted = ui_page.evaluate("""async () => {
      const store = await import("/static/data/questions-store.js");
      await store.loadQuestions();
      return window.__painted;
    }""")
    assert painted == 1, "an explicit read did not reach a subscriber that had just mounted"
    expect(ui_page.locator("#q-badge")).to_have_text("1")
