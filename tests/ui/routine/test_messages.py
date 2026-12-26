"""The routine page's messages: composing, changing and withdrawing one, and what each folder
holds."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from rsched.messages.reports import ledger
from ui_helpers import visible_toast


def test_messages_inbox_compose_edit_withdraw(ui, ui_page):
    """A note for the next run lives as one file in the routine's inbox: queueing writes it, an
    edit rewrites the SAME file, withdrawing removes it."""
    ui_page.goto(f"{ui.url}#/routine/uir")
    ui_page.wait_for_selector("h2:has-text('Messages')")
    box = ui_page.locator('textarea[data-persist="nextrun-msg-uir"]')
    expect(box).to_be_visible()
    box.fill("re-check the freelance portals after the login fix")
    ui_page.get_by_role("button", name="Queue for next run").click()
    expect(visible_toast(ui_page)).to_contain_text("next run reads it")

    inbox = ui.routine_dir("uir") / "inbox"
    card = ui_page.locator(".msg-item.inbox", has_text="re-check the freelance portals")
    expect(card).to_be_visible()
    expect(card).to_contain_text("you")            # web-queued → labelled as the user's own
    msgs = list(inbox.glob("msg-*.json"))
    assert len(msgs) == 1
    assert "re-check the freelance portals" in json.loads(msgs[0].read_text())["text"]

    # edit in place: the SAME file is rewritten, never a second message
    card.locator("button", has_text="edit").click()
    ta = ui_page.locator(".msg-item.inbox textarea")
    expect(ta).to_have_value("re-check the freelance portals after the login fix")
    ta.fill("only the login fix, portals can wait")
    ui_page.locator(".msg-item.inbox button", has_text="save").click()
    expect(ui_page.locator(".msg-item.inbox", has_text="portals can wait")).to_be_visible()
    msgs = list(inbox.glob("msg-*.json"))
    assert len(msgs) == 1
    assert json.loads(msgs[0].read_text())["text"] == "only the login fix, portals can wait"

    ui_page.locator(".msg-item.inbox button", has_text="withdraw").click()
    expect(ui_page.locator(".msg-item.inbox")).to_have_count(0)
    expect(ui_page.locator(".msg-empty")).to_be_visible()
    assert list(inbox.glob("msg-*.json")) == []


def test_messages_folders_and_outbox_retract(ui, ui_page, make_routine):
    """The other three folders: read shows what runs consumed (read-only, linked to the
    consuming run), received shows picked-up hand-offs, and outbox carries the ONE write —
    retracting a not-yet-consumed addressed report removes the delivery from the target's
    inbox and the ledger records it (docs/messages.md)."""
    peer = make_routine(slug="peer")
    consumed = ui.routine_dir("uir") / "runs" / "20260101-000000" / "consumed"
    consumed.mkdir(parents=True, exist_ok=True)
    (consumed / "msg-0.json").write_text(
        json.dumps({"text": "old note", "ts": "2025-12-31T00:00:00"}), encoding="utf-8")
    _, rid, _ = ledger.file_report(ui.routines, routine="uir", run_id="uir:1",
                                 title="pending hand-off", detail="please fix it",
                                 target="peer", target_dir=peer)
    _, rid2, _ = ledger.file_report(ui.routines, routine="uir", run_id="uir:1",
                                  title="landed hand-off", target="peer", target_dir=peer)
    ledger.stamp_delivered(ui.routines, [{"report": rid2}], run_id="peer:20260102-000000")

    ui_page.goto(f"{ui.url}#/routine/uir")
    ui_page.wait_for_selector("h2:has-text('Messages')")
    expect(ui_page.locator(".msg-tab", has_text="Outbox 1")).to_be_visible()

    ui_page.locator(".msg-tab", has_text="Read 1").click()
    read_card = ui_page.locator(".msg-item.read", has_text="old note")
    expect(read_card).to_be_visible()
    expect(read_card.locator("a", has_text="consumed by run")).to_have_attribute(
        "href", "#/run/uir:20260101-000000")
    expect(read_card.locator("button")).to_have_count(0)          # history is read-only
    # an absent optional (this row has no report id) must render NOTHING — a ternary null
    # fed to the native DOM append stringifies to a literal "null"
    assert "null" not in read_card.inner_text()

    ui_page.locator(".msg-tab", has_text="Received 1").click()
    received = ui_page.locator(".msg-item.received", has_text="landed hand-off")
    expect(received).to_contain_text("→ peer")
    expect(received.locator("a", has_text="picked up")).to_be_visible()
    assert "null" not in received.inner_text()                    # detail is empty here

    ui_page.locator(".msg-tab", has_text="Outbox 1").click()
    out = ui_page.locator(".msg-item.outbox", has_text="pending hand-off")
    expect(out).to_contain_text("please fix it")
    out.locator("button", has_text="retract").click()
    ui_page.locator(".modal-overlay button", has_text="retract").click()
    expect(visible_toast(ui_page)).to_contain_text("retracted")
    expect(ui_page.locator(".msg-item.outbox")).to_have_count(0)
    expect(ui_page.locator(".msg-tab", has_text="Outbox 0")).to_be_visible()
    assert not (peer / "inbox" / f"msg-rep-{rid}.json").exists()
    rows = {r["id"]: r for r in ledger.read_reports(ledger.reports_path(ui.routines))}
    assert rows[rid]["retracted"]["ts"]
