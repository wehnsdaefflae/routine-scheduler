"""ONE RENDERING PER DECISION, and the agent-facing path beside it: the Decisions page draws each
decision exactly once, through its card's own A2UI controls, which still answer and still settle
into a receipt; and `GET /api/questions/{qid}/a2ui` still composes a renderable envelope, the
transport a routine streaming its own ask uses.
"""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import answered_row


def test_the_page_renders_each_decision_exactly_once(ui, ui_page):
    """No second rendering and no fold offering one, and the card is NOT bare: its own answer
    controls are drawn through A2UI."""
    ui.seed_question("uir", "q-a2p-1", "Should the renderer ship hand-written?",
                     options=["yes", "no"])
    ui_page.goto(f"{ui.url}/#/questions")
    card = ui_page.locator(".question-item")
    expect(card).to_have_count(1)
    expect(ui_page.locator(".q-a2ui")).to_have_count(0)
    expect(ui_page.get_by_text("render through A2UI")).to_have_count(0)
    # exactly one A2UI surface on the page: the card's own
    expect(ui_page.locator(".a2-surface")).to_have_count(1)
    expect(card.locator(".a2-surface")).to_have_count(1)


def test_the_cards_own_controls_still_answer(ui, ui_page):
    """The card's A2UI-drawn controls post to `POST /api/questions/{qid}/answer` and the decision
    stops being open. It re-renders as the settled receipt rather than vanishing, so the property
    is the card's CLASS and not its absence."""
    ui.seed_question("uir", "q-a2p-3", "Ship it?", options=["ship", "hold"])
    ui_page.goto(f"{ui.url}/#/questions")
    # The options are DRAWN components, not hand-built buttons — `.a2-node` is what the
    # renderer emits.
    options = ui_page.locator(".answer-opts button.a2-node")
    expect(options).to_have_count(2)
    with ui_page.expect_request(
            lambda r: r.method == "POST"
            and r.url.endswith("/api/questions/q-a2p-3/answer")) as sent:
        options.first.click()
    assert "ship" in sent.value.post_data_json["text"], sent.value.post_data_json
    expect(ui_page.locator('.question-item.answered:has-text("Ship it?")')).to_have_count(1)
    expect(ui_page.locator('.question-item:not(.answered):has-text("Ship it?")')
           ).to_have_count(0)


def test_the_agent_facing_route_still_composes_a_renderable_surface(ui, ui_page):
    """A routine streaming its own ask reads the decision through `GET /api/questions/{qid}/a2ui`,
    and the route answers with an envelope the renderer accepts, carrying the richer vocabulary
    the console's own controls do not use."""
    ui.seed_question("uir", "q-a2p-2", "Which route for the renderer?",
                     options=["a — hand-written", "b — upstream SDK"],
                     default="a — hand-written")
    ui_page.goto(f"{ui.url}/#/questions")
    # The served envelope is drawn by the protocol's own renderer, exactly as a transport would
    # feed it: the route is the agent surface, so no console module stands between the two.
    ui_page.evaluate(
        """async () => {
             const {api} = await import('/static/data/api.js');
             const {SurfaceStore} = await import('/static/a2ui/surface.js');
             const {mountSurface} = await import('/static/a2ui/render.js');
             await import('/static/a2ui/widgets-layout.js');
             await import('/static/a2ui/widgets-input.js');
             const message = await api('/api/questions/q-a2p-2/a2ui');
             const store = new SurfaceStore();
             store.apply(message);
             const host = document.createElement('div');
             host.id = 'agent-path';
             document.body.append(host);
             mountSurface(host, store, message.createSurface.surfaceId);
           }""")
    mounted = ui_page.locator("#agent-path")
    # the richer vocabulary the protocol has and the console's own controls do not
    expect(mounted.locator(".a2-chip")).to_have_count(2)
    expect(mounted.locator(".a2-error")).to_have_count(0)


def test_the_settled_receipt_still_renders(ui, ui_page):
    """An answered decision keeps what was said, says what became of it, and still offers revise.
    """
    ui.seed_question("uir", "q-a2p-5", "Was it answered?")
    answered = ui.routine_dir("uir") / "inbox" / "answer-q-a2p-5.json"
    answered.parent.mkdir(parents=True, exist_ok=True)
    answered.write_text('{"qid": "q-a2p-5", "text": "it was"}', encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/questions?view=answered")
    expect(ui_page.locator(".question-item.answered")).to_have_count(1)
    card = answered_row(ui_page)
    expect(card).to_contain_text("it was")
    expect(card.get_by_role("button", name="revise")).to_have_count(1)
