"""The run page's composer: what each message mode sends, the draft it keeps, the recipe checkbox,
the deliberation level, and its shape on a phone."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json
from rsched.messages.inbox import drain_messages
from ui_helpers import (
    RUN_MENU,
    open_menu,
    visible_toast,
)


def test_the_input_injects_into_a_live_run_and_continues_an_ended_one(ui, ui_page):
    """One input whose purpose the run's state decides: it injects into a live run and continues an
    ended one."""
    ui.seed_run("uir", "20260715-110000", "running")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-110000")
    # no mode <select>: a live run's input injects (shown by its placeholder), a
    # terminal run's input continues the run; the destination is implied by run state.
    ui_page.locator('textarea[placeholder="inject a message into the run…"]').fill("mid-run note")
    assert ui_page.locator('select[title="where this message goes"]').count() == 0
    # attachments ride a run message too: picking a file shows a chip; the send
    # stores it under the routine's attachments/ and the inbox message records the rel
    ui_page.locator('input[type="file"]').set_input_files(
        {"name": "shot.png", "mimeType": "image/png", "buffer": b"\x89PNG fake"})
    expect(ui_page.locator(".attach-chip")).to_contain_text("shot.png")
    ui_page.get_by_role("button", name="send", exact=True).click()
    expect(visible_toast(ui_page)).to_be_visible()
    inbox = ui.routine_dir("uir") / "inbox"
    assert any("mid-run note" in m.read_text(encoding="utf-8")
               for m in inbox.glob("msg-*.json"))
    msg = next(json.loads(m.read_text(encoding="utf-8")) for m in inbox.glob("msg-*.json")
               if "mid-run note" in m.read_text(encoding="utf-8"))
    assert msg["attachments"] and msg["attachments"][0].startswith("attachments/")
    assert (ui.routine_dir("uir") / msg["attachments"][0]).is_file()
    expect(ui_page.locator(".attach-chip")).to_have_count(0)   # chips clear after send

    ui.seed_run("uir", "20260715-120000", "finished", summary="done")
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-120000")
    # A hash-only goto returns before the new view mounts: wait for THIS run's composer, whose
    # placeholder is set once the view reads the run as terminal.
    composer_input = ui_page.locator('div.composer textarea[placeholder$="(continues this run)"]')
    expect(composer_input).to_have_count(1)
    # an ended run's input always continues it: no mode <select> either
    assert ui_page.locator('select[title="where this message goes"]').count() == 0
    # on a narrow screen the input takes its OWN full-width line and send wraps BENEATH
    # it. One snapshot of the three boxes, never measured across a re-layout.
    ui_page.set_viewport_size({"width": 400, "height": 900})
    box = ui_page.locator("div.composer").evaluate("""(row) => {
        const at = (n) => n.getBoundingClientRect(), input = at(row.querySelector('textarea'));
        const send = [...row.querySelectorAll('button')].find((b) => b.textContent === 'send');
        return {row: at(row).width, input: input.width, bottom: input.bottom, send: at(send).top};
    }""")
    assert box["input"] >= box["row"] * 0.9, f"composer input not full-width: {box}"
    assert box["send"] >= box["bottom"] - 1, f"send button did not wrap below the input: {box}"
    ui_page.set_viewport_size({"width": 1280, "height": 900})   # restore for the rest
    ui_page.locator('textarea[placeholder^="message…"]').fill("continue please")
    ui_page.get_by_role("button", name="send", exact=True).click()
    expect(visible_toast(ui_page)).to_contain_text("continue the conversation")
    assert any("continue please" in m.read_text(encoding="utf-8")
               for m in inbox.glob("msg-*.json"))


def test_a_draft_survives_a_reload_and_goes_when_it_is_sent(ui, ui_page):
    """A draft survives a reload of the page and goes when it is sent (F215)."""
    ui.seed_run("uir", "20260729-140000", "running")
    ui_page.goto(f"{ui.url}/#/run/uir:20260729-140000")
    composer = ui_page.locator('textarea[data-persist="run-msg"]')
    expect(composer).to_be_visible()
    composer.fill("a draft I am still writing")
    # refresh — the draft must come back (was broken: placeholder-keyed draft lost when the
    # placeholder changed)
    ui_page.reload()
    composer = ui_page.locator('textarea[data-persist="run-msg"]')
    expect(composer).to_have_value("a draft I am still writing")
    # sending clears the input
    composer.fill("mid-run note to send")
    ui_page.get_by_role("button", name="send", exact=True).click()
    expect(visible_toast(ui_page)).to_be_visible()
    expect(composer).to_have_value("")


def test_only_an_ended_run_offers_a_continuation_that_may_edit_the_recipe(ui, ui_page):
    """Beside an ended run's input a box, off by default, lets the continuation edit the recipe,
    and the placeholder says so; a live run has none (D37)."""
    ui.seed_run("uir", "20260723-090000", "running")
    ui_page.goto(f"{ui.url}/#/run/uir:20260723-090000")
    assert ui_page.locator('select[title="where this message goes"]').count() == 0  # F237
    expect(ui_page.get_by_label("editable recipe")).to_be_hidden()

    ui.seed_run("uir", "20260723-100000", "finished", summary="done")
    ui_page.goto(f"{ui.url}/#/run/uir:20260723-100000")
    chk = ui_page.get_by_label("editable recipe")
    expect(chk).to_be_visible()
    expect(chk).not_to_be_checked()                     # off by default
    chk.check()
    expect(ui_page.locator('textarea[placeholder*="may edit the routine"]')).to_be_visible()
    chk.uncheck()
    expect(ui_page.locator(
        'textarea[placeholder="message… (continues this run)"]')).to_be_visible()


def test_the_deliberation_slider_relevels_a_live_run(ui, ui_page):
    """The run view's ⚙ deliberation control re-levels a LIVE run: one arrow key on the
    slider posts to /runs/{id}/deliberation and the signal lands in control.json
    (run-scoped, applied by the engine at the next turn boundary)."""
    run_dir = ui.seed_run("uir", "20260716-090000", "running")
    ui_page.goto(f"{ui.url}/#/run/uir:20260716-090000")
    open_menu(ui_page, RUN_MENU)       # the control rides the run's ⋯ menu
    ui_page.locator(".more-pop details", has_text="⚙ deliberation").locator("summary").click()
    slider = ui_page.locator('.delib input[type="range"]')
    slider.focus()
    slider.press("ArrowRight")                        # standard → deliberate
    expect(visible_toast(ui_page)).to_contain_text("takes effect next turn")
    ctrl = json.loads((run_dir / "control.json").read_text(encoding="utf-8"))
    assert ctrl["set_deliberation"]["level"] == "deliberate"
    assert ctrl["set_deliberation"]["ts"]


def test_run_composer_textarea_stacks_on_narrow(ui, ui_page):
    """A message is prose of several lines, so the field is always a text area, and on a narrow
    screen it has its row to itself with send beneath it (F346)."""
    ui.seed_run("uir", "20260815-090000", "running")
    ui_page.set_viewport_size({"width": 420, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:20260815-090000")
    box = ui_page.locator('div.composer textarea[data-persist="run-msg"]')
    expect(box).to_be_visible()
    send = ui_page.locator("div.composer button", has_text="send")
    bb, sb = box.bounding_box(), send.bounding_box()
    assert sb["y"] >= bb["y"] + bb["height"] - 1, \
        f"send must wrap BELOW the full-width message field, got field={bb} send={sb}"


def test_a_message_stands_as_unread_until_a_run_has_read_it(ui, ui_page):
    """A run held inside one step reads nothing: the page says that the message waits, and that an
    abort does not lose it, until a run takes it."""
    run_dir = ui.seed_run("uir", "20260731-090000", "running")
    ui_page.goto(f"{ui.url}/#/run/uir:20260731-090000")
    strip = ui_page.locator("[data-unread]")
    ui_page.locator('textarea[data-persist="run-msg"]').fill("remove the local mirror")
    expect(strip).to_be_hidden()
    ui_page.get_by_role("button", name="send", exact=True).click()
    expect(strip).to_contain_text("waiting — not read yet")
    expect(strip).to_contain_text("remove the local mirror")
    expect(strip).to_contain_text("not lost if the run ends or is aborted first")

    status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    atomic_write_json(run_dir / "status.json", {**status, "state": "failed"})
    expect(strip).to_contain_text("the next run reads it when it starts")
    expect(strip).to_contain_text("ended without reading it")

    drain_messages(ui.routine_dir("uir"), run_dir / "consumed")
    ui_page.reload()
    expect(ui_page.locator('textarea[data-persist="run-msg"]')).to_be_visible()
    expect(strip).to_be_hidden()
