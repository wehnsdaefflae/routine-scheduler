"""The attachment picker (components/files/file-picker.js): its chips are buttons, and a file picked
beside a routine's brief is on disk before Run now starts the run that reads it."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import until


def test_an_attachment_chip_is_a_button_the_keyboard_can_press(ui, ui_page, tmp_path):
    """Removed from the keyboard, with the focus kept on the chips that are left and not dropped to
    the page."""
    first, second = tmp_path / "notes.txt", tmp_path / "plan.txt"
    first.write_text("x", encoding="utf-8")
    second.write_text("y", encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/conversations")
    ui_page.locator(".conv-new input[type=file]").set_input_files([str(first), str(second)])

    chip = ui_page.get_by_role("button", name="remove notes.txt")
    expect(chip).to_be_visible()
    chip.focus()
    ui_page.keyboard.press("Enter")
    expect(ui_page.locator(".attach-chip")).to_have_count(1)
    # focus stays on the chips rather than falling to the page
    expect(ui_page.get_by_role("button", name="remove plan.txt")).to_be_focused()
    ui_page.keyboard.press(" ")
    expect(ui_page.locator(".attach-chip")).to_have_count(0)


def test_run_now_files_a_picked_file_before_it_fires_the_run(ui, ui_page, tmp_path):
    """The start of a run carries a short brief and no file, so the page uploads through the
    messages route FIRST. The order is read off the wire and the file is found where the engine
    resolves it."""
    shot = tmp_path / "connection.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    ui_page.goto(f"{ui.url}/#/routine/uir")

    brief = ui_page.locator('textarea[data-persist="nextrun-msg-uir"]')
    expect(brief).to_have_count(1)
    brief.fill("This is my connection")
    picker = ui_page.locator(".msg-composer input[type=file]")
    expect(picker).to_have_count(1)
    picker.set_input_files([str(shot)])
    expect(ui_page.locator(".attach-chip")).to_have_count(1)

    run_now = ui_page.locator("[data-run-now]")
    expect(run_now).to_have_count(1)
    posts: list[str] = []
    ui_page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    with ui_page.expect_request(lambda r: r.method == "POST"
                                and r.url.endswith("/api/routines/uir/run")):
        run_now.click()

    filed = [u for u in posts if u.endswith("/api/routines/uir/messages")]
    fired = [u for u in posts if u.endswith("/api/routines/uir/run")]
    assert filed, f"the picked file was never uploaded — POSTs seen: {posts}"
    assert posts.index(filed[0]) < posts.index(fired[0]), \
        f"the run was fired before the file was filed: {posts}"
    # and it really landed where the engine will resolve it from
    until(lambda: [p.name for p in (ui.routines / "uir" / "attachments").glob("*connection.png")],
          what="the uploaded attachment on disk")
    inbox = list((ui.routines / "uir" / "inbox").glob("msg-*.json"))
    assert inbox, "no inbox message carries the attachment"
