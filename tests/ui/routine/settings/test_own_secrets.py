"""A routine's own secrets on its page."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import held_requests, round_trip, unfold, until, visible_toast


def test_own_secrets_set_shadow_and_remove(ui, ui_page):
    """The routine's own secrets are written from its own page. A name the central store has too is
    labelled as shadowing it, since a value silently overriding a shared one is the confusion to
    prevent, and only NAMES ever return to the browser."""
    from rsched.secrets import store as secrets

    secrets.set_secret("SFTP_USER", "the-shared-one")
    ui_page.goto(f"{ui.url}#/routine/uir")
    unfold(ui_page)
    ui_page.wait_for_selector("h2:has-text('Own secrets')")

    ui_page.locator("[data-own-secret-key]").fill("SFTP_USER")
    ui_page.locator("[data-own-secret-value]").fill("mine-only")
    ui_page.locator("[data-own-secret-set]").click()
    expect(visible_toast(ui_page)).to_contain_text("SFTP_USER saved")

    row = ui_page.locator('[data-own-secret="SFTP_USER"]')
    expect(row).to_be_visible()
    expect(row).to_contain_text("overrides the central store")
    assert secrets.load_routine_secrets("uir") == {"SFTP_USER": "mine-only"}
    assert secrets.load_secrets()["SFTP_USER"] == "the-shared-one"     # central untouched

    row.get_by_role("button", name="remove").click()
    expect(visible_toast(ui_page)).to_contain_text("SFTP_USER removed")
    expect(ui_page.locator('[data-own-secret="SFTP_USER"]')).to_have_count(0)
    assert secrets.load_routine_secrets("uir") == {}


def test_an_own_secret_is_set_and_removed_once_per_press(ui, ui_page):
    """Both buttons sent their request again on a second press — a second PUT, and a second
    DELETE answering 404 over the success. They rest while it is out (util.js act), as the
    Settings → Secrets buttons do."""
    from rsched.secrets import store as secrets

    ui_page.goto(f"{ui.url}#/routine/uir")
    unfold(ui_page)
    ui_page.wait_for_selector("h2:has-text('Own secrets')")
    writes = "**/api/routines/uir/secrets**"
    ui_page.locator("[data-own-secret-key]").fill("ONCE_ONLY")
    ui_page.locator("[data-own-secret-value]").fill("v")
    with held_requests(ui_page, writes) as sent:
        ui_page.locator("[data-own-secret-set]").dblclick()
        until(lambda: sent, what="the write", page=ui_page)
        round_trip(ui_page)
        assert [r.request.method for r in sent] == ["PUT"]
    row = ui_page.locator('[data-own-secret="ONCE_ONLY"]')
    expect(row).to_be_visible()
    with held_requests(ui_page, writes) as sent:
        row.get_by_role("button", name="remove").dblclick()
        until(lambda: sent, what="the removal", page=ui_page)
        round_trip(ui_page)
        assert [r.request.method for r in sent] == ["DELETE"]
    expect(row).to_have_count(0)
    assert secrets.load_routine_secrets("uir") == {}
    expect(visible_toast(ui_page)).to_contain_text("ONCE_ONLY removed")
