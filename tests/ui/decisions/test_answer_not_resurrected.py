"""An answer this console just sent is never repainted as open by a list read before it, and
nothing but that answer is protected (data/questions-store.js)."""

from __future__ import annotations

import re
from contextlib import contextmanager

from playwright.sync_api import expect

from ui_helpers import bus_event, held_requests, until

LIST = re.compile(r"/api/questions(\?settled=\d+)?$")   # the page asks for its window

#: Join the list read that is in flight, so its painted snapshot can be awaited after the release.
JOIN = """async () => {
  const store = await import('/static/data/questions-store.js');
  window.__read = { list: store.loadQuestions() };
}"""
ANSWERED = """async (qid) => {
  const { items } = await window.__read.list;
  return Boolean(items.find((q) => q.qid === qid).answered);
}"""


@contextmanager
def _list_read_in_flight(page):
    """A list read that BEGAN before the block and is answered only after it."""
    with held_requests(page, LIST) as held:
        bus_event(page, "run_state")
        until(lambda: held, what="the in-flight list read", page=page)
        page.evaluate(JOIN)
        yield


def test_a_stale_list_does_not_reopen_an_answered_question(ui, ui_page):
    """The reply of a list read that began before the answer still lists the question as open:
    painting it would put a live answer button back over the settled card."""
    ui.seed_question("uir", "q-color", "Which color should the report use?",
                     options=["red", "blue"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    with _list_read_in_flight(ui_page):
        card.get_by_role("button", name="1 · red").click()
        expect(card).to_contain_text("answered")
    assert ui_page.evaluate(ANSWERED, "q-color") is True      # the stale list has been painted

    expect(card).to_contain_text("answered")
    assert card.get_by_role("button", name="1 · red").count() == 0, \
        "the stale list rebuilt an enabled answer button over the settled card"


def test_a_fresh_list_read_still_speaks_for_the_server(ui, ui_page):
    """The protection is not a lock: a read that BEGAN after the answer is authoritative, so an
    expiry, a revision or a deletion gets through."""
    ui.seed_question("uir", "q-color", "Which color should the report use?",
                     options=["red", "blue"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    card.get_by_role("button", name="1 · red").click()
    expect(card).to_contain_text("answered")
    (ui.routine_dir("uir") / "inbox" / "answer-q-color.json").unlink()     # open again on disk

    reopened = ui_page.evaluate("""async () => {
      const store = await import('/static/data/questions-store.js');
      const { items } = await store.loadQuestions();
      return !items.find((q) => q.qid === 'q-color').answered;
    }""")
    assert reopened, "a list read after the answer was overruled by this console's own mark"


def test_an_intermediate_reply_is_not_marked_answered(ui, ui_page):
    """An ask-back leaves the question OPEN by design: recorded as answered, the store would hide
    a question that is still waiting."""
    ui.seed_question("uir", "q-color", "Which color should the report use?", mode="blocking")
    ui_page.goto(f"{ui.url}/#/questions")
    expect(ui_page.locator(".question-item")).to_be_visible()
    ui_page.evaluate("""async () => {
      const { answerForm } = await import('/static/components/decisions/answer-form.js');
      const form = window.__form = answerForm(
        { qid: 'q-color', question: 'x', options: [], mode: 'blocking' },
        { askBack: true, submitText: async () => ({ ok: true }) });
      document.body.append(form.node);
      form.input.value = 'what do you mean by color?';
    }""")
    with _list_read_in_flight(ui_page):
        ui_page.evaluate("() => window.__form.submit(true)")

    assert ui_page.evaluate(ANSWERED, "q-color") is False
    # the page's own card still asks; the mounted form carries the same draft key
    expect(ui_page.locator('.question-item textarea[data-persist="answer-q-color"]')
           ).to_be_visible()
