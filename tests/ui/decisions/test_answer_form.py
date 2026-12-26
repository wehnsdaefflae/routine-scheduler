"""The ONE answer form (components/decisions/answer-form.js) as a Decisions card shows it: drawn by
the A2UI renderer, answered through the one answer route, with the field and the extra controls its
host lent it kept through every repaint."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from ui_helpers import held_requests, until

ANSWER = re.compile(r"/api/questions/q-form/answer$")
OPTIONS = ["through A2UI", "by hand"]


def _open_form(ui, page):
    """The Decisions page with one open question on it; returns its card and the card's form."""
    ui.seed_question("uir", "q-form", "Which way should the form render?", options=OPTIONS)
    page.goto(f"{ui.url}/#/questions")
    card = page.locator(".question-item")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("Which way should the form render?")
    form = card.locator('[data-answer-form="q-form"]')
    expect(form).to_have_count(1)
    return card, form


def test_a_card_is_drawn_once_and_its_option_answers(ui, ui_page):
    """One surface per decision, its options drawn components, and a click on one posts that option
    to the answer route and settles the card: a second rendering would be a second place to
    answer."""
    card, form = _open_form(ui, ui_page)
    expect(ui_page.locator(".a2-surface")).to_have_count(1)
    expect(form.locator(".a2-surface")).to_have_count(1)
    options = form.locator(".answer-opts button.a2-node")
    expect(options).to_have_count(2)
    expect(options.first).to_have_text("1 · through A2UI")
    expect(form.locator(".a2-error")).to_have_count(0)
    with ui_page.expect_request(lambda r: r.method == "POST" and ANSWER.search(r.url)) as sent:
        options.first.click()
    assert sent.value.post_data_json.get("text") == "through A2UI", sent.value.post_data_json
    expect(card).to_contain_text("answered")
    expect(ui_page.locator(".question-item.answered")).to_have_count(1)
    expect(ui_page.locator(".question-item:not(.answered)")).to_have_count(0)


def test_a_repaint_leaves_the_hosts_own_answer_field_alone(ui, ui_page):
    """Sending writes the lock, which repaints the whole surface: the field must be the very same
    element with its text in it, because its host holds it for the focus order and the draft."""
    card, form = _open_form(ui, ui_page)
    box = form.locator('textarea[data-persist="answer-q-form"]')
    box.fill("render it through the protocol")
    box.evaluate("(field) => field.setAttribute('data-same-node', 'yes')")
    with held_requests(ui_page, ANSWER) as held:
        form.get_by_role("button", name="answer", exact=True).click()
        until(lambda: held, what="the answer POST", page=ui_page)
        same = form.locator('textarea[data-same-node="yes"]')
        expect(same).to_have_value("render it through the protocol")
        expect(form.get_by_role("button", name="1 · through A2UI")).to_be_disabled()
    expect(card).to_contain_text("answered")


def test_the_send_is_the_bands_one_commit(ui, ui_page):
    """The coloured control says which one commits, so the send is the only one: the options beside
    it are compact choices. Read as the class the stylesheet paints."""
    _card, form = _open_form(ui, ui_page)
    expect(form.get_by_role("button", name="answer", exact=True)
           ).to_have_class("btn primary a2-node")
    options = form.locator(".answer-opts button.a2-node")
    expect(options).to_have_count(2)
    expect(options.first).to_have_class("btn small a2-node")
    expect(form.locator("button.primary")).to_have_count(1)


def test_the_extra_controls_a_host_lends_are_mounted_inside_the_form(ui, ui_page):
    """The Decisions card lends its own controls (decline, snooze, answer & run now): they belong in
    the form's row, not beside a surface that lost them."""
    _card, form = _open_form(ui, ui_page)
    expect(form.locator("[data-decline]")).to_be_visible()
    expect(form.locator("[data-answer-run-now]")).to_be_visible()
    expect(form.locator(".a2-error")).to_have_count(0)


def test_a_form_that_is_lent_no_extra_controls_reports_no_missing_ones(ui, ui_page):
    """Most hosts lend none. A surface that names a slot nobody registered draws an error box, so
    the slot must not be declared at all, and the rest of the form must still be there."""
    ui.seed_run("uir", "20260715-100000", "waiting_user",
                question={"qid": "q-xs", "question": "Which path?", "options": ["a", "b"],
                          "default": "a", "asked": "20260715-100000"})
    ui.seed_question("uir", "q-xs", "Which path?", mode="blocking", default="a")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-100000")
    form = ui_page.locator(".panel.warn", has_text="Which path?").locator(
        '[data-answer-form="q-xs"]')
    expect(form).to_have_count(1)
    expect(form.locator("textarea")).to_have_count(1)
    expect(form.get_by_role("button", name="answer", exact=True)).to_be_visible()
    expect(form.locator(".a2-error")).to_have_count(0)


@pytest.mark.renders_errors
def test_a_slot_with_no_host_node_says_so_where_the_field_belongs(ui, ui_page):
    """A slot never registered is a composition defect and is reported in place with its code: an
    empty row cannot be told from a question that takes no typed answer."""
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    out = ui_page.evaluate("""async () => {
        const render = await import('/static/a2ui/render.js');
        const surface = await import('/static/a2ui/surface.js');
        const host = await import('/static/a2ui/widgets-answer.js');
        await import('/static/a2ui/widgets-layout.js');
        const slot = document.createElement('div');
        const node = document.createElement('div');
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
    assert out == {"drawn": "the rest of the surface drew", "code": "MISSING_SLOT",
                   "registered": True, "lent": True}


def test_the_agent_facing_route_composes_a_surface_the_renderer_draws(ui, ui_page):
    """`GET /api/questions/{qid}/a2ui` is the transport of a routine that streams its own ask, so
    what it serves is fed to the renderer as a transport would feed it, with no console module in
    between."""
    ui.seed_question("uir", "q-agent", "Which route for the renderer?",
                     options=["a — hand-written", "b — upstream SDK"],
                     default="a — hand-written")
    ui_page.goto(f"{ui.url}/#/questions")
    ui_page.evaluate("""async () => {
        const {api} = await import('/static/data/api.js');
        const {SurfaceStore} = await import('/static/a2ui/surface.js');
        const {mountSurface} = await import('/static/a2ui/render.js');
        await import('/static/a2ui/widgets-layout.js');
        await import('/static/a2ui/widgets-input.js');
        const message = await api('/api/questions/q-agent/a2ui');
        const store = new SurfaceStore();
        store.apply(message);
        const host = document.createElement('div');
        host.id = 'agent-path';
        document.body.append(host);
        mountSurface(host, store, message.createSurface.surfaceId);
    }""")
    mounted = ui_page.locator("#agent-path")
    expect(mounted.locator(".a2-chip")).to_have_count(2)
    expect(mounted.locator(".a2-error")).to_have_count(0)
