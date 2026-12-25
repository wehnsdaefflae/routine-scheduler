"""The ONE answer form RENDERED THROUGH A2UI: the Decisions card's form is a surface drawn by the
protocol's renderer, its options post to the one answer route, the field it hands its host
survives every repaint, the one-answer-in-flight lock travels as DATA, and a host slot naming a
node the host never provided is reported in place.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from ui_helpers import hold_requests, release, until

ANSWER = re.compile(r"/api/questions/q-af1/answer$")


def test_the_decisions_card_draws_its_answer_form_as_an_a2ui_surface(ui, ui_page):
    """The card's form is an `.a2-surface` inside the form's own node, its option buttons are
    `.a2-node` components of the host catalog, and clicking one reaches `POST
    /api/questions/{qid}/answer`, the one answer route."""
    ui.seed_question("uir", "q-af1", "Which way should the form render?",
                     options=["through A2UI", "by hand"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    expect(card).to_contain_text("Which way should the form render?")
    # The form's own node, and the renderer's surface INSIDE it: the positive fact this test
    # rests on, before anything is counted or clicked.
    form = card.locator('[data-answer-form="q-af1"]')
    expect(form).to_have_count(1)
    expect(form.locator(".a2-surface")).to_have_count(1)
    # The options are drawn components, not hand-built buttons: `.a2-node` is what the renderer
    # core puts on every component it draws, whichever catalog drew it.
    options = form.locator(".answer-opts button.a2-node")
    expect(options).to_have_count(2)
    expect(options.first).to_have_text("1 · through A2UI")
    expect(form.locator(".a2-error")).to_have_count(0)
    with ui_page.expect_request(
            lambda r: r.method == "POST" and r.url.endswith("/api/questions/q-af1/answer")) as sent:
        options.first.click()
    assert sent.value.post_data_json.get("text") == "through A2UI", sent.value.post_data_json
    expect(card).to_contain_text("answered")


def test_the_renderers_repaint_leaves_the_hosts_own_answer_field_alone(ui, ui_page):
    """The renderer repaints the whole surface on every write to the data model, while the form's
    hosts hold its field for its lifetime (focus order, draft key, value). So the field is mounted
    through a host slot: this marks the live element, holds the answer POST open so the `/sending`
    write repaints mid-flight, and asserts the very same element is there with its text while the
    option buttons are dead."""
    ui.seed_question("uir", "q-af1", "Which way should the form render?",
                     options=["through A2UI", "by hand"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_be_visible()
    box = card.locator('textarea[data-persist="answer-q-af1"]')
    expect(box).to_have_count(1)
    box.fill("render it through the protocol")
    # Mark the LIVE element: an attribute set from the page survives only if this exact node
    # survives, which is the whole property under test.
    ui_page.evaluate("""() => document
        .querySelector('textarea[data-persist="answer-q-af1"]')
        .setAttribute('data-same-node', 'yes')""")
    held = hold_requests(ui_page, ANSWER)
    card.get_by_role("button", name="answer", exact=True).click()
    until(lambda: held, what="the answer POST", page=ui_page)
    # The repaint has happened by now (the lock is written before the call is awaited), so the
    # field is either the same node or it is not.
    expect(card.locator('textarea[data-same-node="yes"]')).to_have_count(1)
    expect(card.locator('textarea[data-same-node="yes"]')).to_have_value(
        "render it through the protocol")
    expect(card.get_by_role("button", name="1 · through A2UI")).to_be_disabled()
    release(ui_page, ANSWER, held)
    expect(card).to_contain_text("answered")


@pytest.mark.renders_errors
def test_a_host_slot_with_no_host_node_says_so_where_the_field_belongs(ui, ui_page):
    """A slot never registered, or whose node has been collected, is a composition defect and is
    reported in place with its code: an empty row cannot be told from a question that takes no
    typed answer."""
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    out = ui_page.evaluate("""async () => {
        const render = await import('/static/a2ui/render.js');
        const surface = await import('/static/a2ui/surface.js');
        const host = await import('/static/a2ui/widgets-answer.js');
        await import('/static/a2ui/widgets-layout.js');
        const slot = document.createElement('div');
        const node = document.createElement('div');
        node.id = 'slot-test-host';
        document.body.append(node);
        const store = new surface.SurfaceStore();
        store.apply({createSurface: {surfaceId: 'slots', catalogId: render.BASIC_CATALOG_ID,
            components: [
                {id: 'root', component: 'Column', children: ['present', 'absent']},
                {id: 'present', component: 'Text', text: 'the rest of the surface drew'},
                {id: 'absent', component: 'HostSlot', slot: 'host-does-not-exist',
                 '@catalogId': host.ANSWER_HOST_CATALOG_ID},
            ]}});
        render.mountSurface(node, store, 'slots');
        return {
            drawn: node.querySelector('.a2-text')?.textContent,
            code: node.querySelector('.a2-error')?.dataset.code,
            registered: render.supportedCatalogIds().includes(host.ANSWER_HOST_CATALOG_ID),
            lent: Boolean(host.slotNode(host.hostSlot(slot)) === slot),
        };
    }""")
    # The positive facts first: the catalog is registered beside the basic one, a real slot is
    # lent back as the very node the host handed over, and the surface's other component drew.
    assert out["registered"] is True, "the answer-host catalog is not registered with the renderer"
    assert out["lent"] is True, "a registered slot did not hand back the host's own node"
    assert out["drawn"] == "the rest of the surface drew"
    assert out["code"] == "MISSING_SLOT", f"the missing slot was not reported in place: {out}"


def test_the_answer_form_draws_its_send_as_the_bands_one_commit(ui, ui_page):
    """The form says what each control MEANS and the catalog decides the paint, so the send is the
    band's ONE commit and the only coloured control, while the options beside it are compact
    choices. Asserted as the class the stylesheet reads."""
    ui.seed_question("uir", "q-af5", "Which control is the one act of this band?",
                     options=["the send", "an option"])
    ui_page.goto(f"{ui.url}/#/questions")
    form = ui_page.locator('[data-answer-form="q-af5"]')
    expect(form.locator(".a2-surface")).to_have_count(1)
    send = form.get_by_role("button", name="answer", exact=True)
    expect(send).to_have_class("btn primary a2-node")
    options = form.locator(".answer-opts button.a2-node")
    expect(options).to_have_count(2)
    expect(options.first).to_have_class("btn small a2-node")
    # The one class string no control may carry any more: `primary` says which control commits,
    # so a second coloured button in one band is the state the vocabulary exists to prevent.
    assert form.locator("button.primary").count() == 1, "a band with two commits"
    expect(form.locator(".a2-error")).to_have_count(0)
