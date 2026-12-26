"""What the new-conversation screen sets before the first message, and that the created conversation
holds it: admin, the honeypot role, rules, caps and budgets, folder access."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from ui_helpers import open_conversation_setup as open_setup
from ui_helpers import (
    picker_ready,
)


def test_new_conversation_admin_toggle_sends_token_on_create(ui, ui_page):
    """The first reply fires on create, so admin armed here rides the CREATE request itself; armed
    afterwards it would miss that reply. An unarmed create carries no token (D66)."""
    ui_page.goto(f"{ui.url}/#/conversations")
    admin = ui_page.get_by_role("button", name="admin", exact=True)
    admin.wait_for()                      # composer mounts after an async fetch
    expect(admin).to_be_visible()                       # off by default
    admin.click()
    dlg = ui_page.locator(".modal-overlay")
    expect(dlg).to_be_visible()
    dlg.locator("input").fill("s3cret-admin-token")
    dlg.get_by_role("button", name="ok").click()
    expect(ui_page.get_by_role("button", name="admin: on")).to_be_visible()

    # starting the conversation now carries the admin header on the CREATE request
    ui_page.locator(".conv-new textarea").fill("plan the week with the full toolset")
    with ui_page.expect_request(
            lambda r: r.url.rstrip("/").endswith("/api/conversations")
            and r.method == "POST") as req:
        ui_page.get_by_role("button", name="start conversation").click()
    assert req.value.headers.get("x-admin-token") == "s3cret-admin-token"


def test_new_conversation_composer_sets_honeypot_role_on_create(ui, ui_page):
    """A conversation can START with an uncensored role: choosing one makes the create request send
    a model per role, so the refusal machinery has it from the first reply on."""
    open_setup(ui, ui_page)
    ui_page.locator(".conv-new textarea").wait_for()
    # the uncensored (honeypot) picker exists and offers catalog models
    hp_select = ui_page.locator('select[title="uncensored model — where refused requests are delivered"]')
    expect(hp_select).to_be_visible()
    # pick the first real option (index 0 is the "none · uncensored off" fallback)
    hp_select.select_option(index=1)
    ui_page.locator(".conv-new textarea").fill("start with a honeypot configured")
    with ui_page.expect_request(
            lambda r: r.url.rstrip("/").endswith("/api/conversations")
            and r.method == "POST") as req:
        ui_page.get_by_role("button", name="start conversation").click()
    body = req.value.post_data or ""
    assert "models" in body and "uncensored" in body


def test_composer_picks_rules_pre_start(ui, ui_page):
    """The rules are recorded when the conversation is created and the first reply fires then, so
    the picker belongs here: unticking one changes what the created conversation holds (F339)."""
    import yaml

    open_setup(ui, ui_page)
    section = ui_page.locator("h2", has_text="General rules")
    expect(section).to_be_visible()
    picker = ui_page.locator(".rulepicker")
    expect(picker).to_be_visible()
    expect(picker.locator("button", has_text="apply")).to_have_count(0)   # pre-start: no save

    rows = picker.locator(".rule-bound")
    expect(rows.first).to_be_visible()
    before = rows.count()
    assert before > 0, "a new conversation should start with rules bound"
    row = rows.first
    dropped = row.locator(".rule-name").inner_text()
    row.locator('input[type="checkbox"]').uncheck()   # stages the unbind; the row stays put

    ui_page.locator(".conv-new textarea").fill("Rules picked up front.")
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**", timeout=15_000)
    slug = ui_page.url.rsplit("/", 1)[-1]

    raw = yaml.safe_load((ui.conversations / slug / "routine.yaml").read_text(encoding="utf-8"))
    assert dropped not in raw["rules"]
    assert len(raw["rules"]) == before - 1


def test_new_conversation_composer_offers_caps_and_budgets(ui, ui_page):
    """The same permission and budget controls as the header of an open conversation, in titled
    sections: set here they govern the first reply, which fires on create."""
    import re

    open_setup(ui, ui_page)
    expect(ui_page.get_by_role("heading", name="Permissions & capabilities",
                               exact=True)).to_be_visible()
    shell_row = ui_page.locator('.avail-row[data-ability="shell"]')
    shell_row.locator('input[type="checkbox"]').check()
    ui_page.locator('input[title="max tokens per reply (-1 = unlimited)"]').fill("55000")
    ui_page.locator(".conv-new textarea").fill("Need a shell for this.")
    ui_page.get_by_role("button", name="start conversation").click()
    expect(ui_page).to_have_url(re.compile(r"#/conversations/"))
    convs = [p for p in ui.conversations.iterdir() if (p / "routine.yaml").exists()]
    assert len(convs) == 1
    raw = yaml.safe_load((convs[0] / "routine.yaml").read_text(encoding="utf-8"))
    assert "shell" in raw["permissions"]
    assert "shell" in raw["capabilities"]["actions"]
    assert raw["budgets"]["max_total_tokens"] == 55000
    tuning = yaml.safe_load((convs[0] / "tuning.yaml").read_text(encoding="utf-8"))
    assert tuning["deliberation"] == "standard"     # the untouched default rides along


def test_new_conversation_composer_folder_access(ui, ui_page):
    """Folder access is granted at create time: a directory picked in the server's own browser is
    on the conversation's config before its first reply boots (D70)."""
    data_dir = ui.tmp / "data"
    data_dir.mkdir(exist_ok=True)
    open_setup(ui, ui_page)
    add = ui_page.get_by_role("button", name="+ add directory…").first   # the read+write editor
    add.wait_for()
    add.click()
    dlg = ui_page.locator(".modal-overlay")
    expect(dlg).to_be_visible()
    picker_ready(dlg)
    dlg.locator("input").fill(str(data_dir))
    dlg.locator("input").press("Enter")               # jump to the typed path
    # the jump is async — the empty-dir hint proves the picker LANDED there (selecting
    # before the load resolves would pick the previous directory)
    expect(dlg.locator(".dirpicker-list")).to_contain_text("empty directory")
    dlg.get_by_role("button", name="select this folder").click()
    expect(ui_page.locator(".root-row", has_text=str(data_dir))).to_be_visible()

    ui_page.locator(".conv-new textarea").fill("work on my data folder")
    with ui_page.expect_request(
            lambda r: r.url.rstrip("/").endswith("/api/conversations")
            and r.method == "POST") as req:
        ui_page.get_by_role("button", name="start conversation").click()
    assert str(data_dir) in (req.value.post_data or "")
    ui_page.wait_for_url("**/conversations/**")
    slug = ui_page.url.rstrip("/").split("/")[-1]
    cfg = yaml.safe_load((ui.conversations / slug / "routine.yaml").read_text(encoding="utf-8"))
    assert str(data_dir) in cfg["fs_write_roots"]
    assert str(data_dir) in cfg["fs_read_roots"]      # write grants imply read
