"""A playbook's setup is shown pre-filled and applied only after one explicit confirmation: the
start waits for an answer, a skipped setup applies nothing, and a confirmed one exactly what is
ticked. Each is read back from the config the first reply starts with."""

from __future__ import annotations

from pathlib import Path

import yaml
from playwright.sync_api import expect

from conversation_page import empty_playbooks
from rsched.library import playbooks
from ui_helpers import open_playbooks

PANEL = ".pb-setup"
CONFIRM = ".pb-setup-confirm"
ITEM = ".pb-setup-item"


def _only_playbook(ui, workdir: Path, readdir: Path | None = None) -> Path:
    """A library whose one playbook asks for the shell and names rules the seeded library really
    holds: a slug it lacks would be dropped by the server without a word."""
    home = empty_playbooks(ui)
    assert (home / "permissions" / "shell.md").is_file()           # the subject of the test
    assert (home / "rules" / "ask-policy.md").is_file()
    playbooks.write_playbook(home, "shell-job", main=(
        "---\nslug: shell-job\ntitle: Do a shell job\n"
        "when: a task is command-line work on a machine\n"
        "axis: the machine and the job\ntags:\n- shell\n"
        "setup:\n"
        "  permissions:\n  - shell\n"
        "  rules:\n  - ask-policy\n  - verify-independently\n"
        f"  workdir: '{workdir}'\n"
        f"  fs_write_roots:\n  - '{workdir}'\n"
        + (f"  fs_read_roots:\n  - '{readdir}'\n" if readdir else "")
        + "  connections: {}\n"
        "  note: shell is the permission this playbook is about\n"
        "---\n\n## Instructions\n1. prove where you are before you act\n"))
    return home


def _config(ui, slug: str) -> dict:
    """The conversation's routine.yaml: what its first reply starts with, because rules and folder
    access are settled before it."""
    return yaml.safe_load((ui.conversations / slug / "routine.yaml").read_text(encoding="utf-8"))


def _start(ui_page) -> str:
    ui_page.get_by_role("button", name="start conversation").click()
    ui_page.wait_for_url("**/conversations/**")
    return ui_page.url.rsplit("/", 1)[-1]


def test_picking_a_playbook_shows_its_setup_prefilled_and_unconfirmed(ui, ui_page):
    """Everything it asks for is listed and ticked, the shell too, and the panel says that nothing
    is applied yet. Before a pick there is no panel to dismiss."""
    workdir = ui.tmp / "proj"
    _only_playbook(ui, workdir)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    # before anything is picked there is no panel at all: an empty box is a thing to read and
    # dismiss, and the state stamp is what this waits for rather than racing the catalog fetch
    expect(ui_page.locator('[data-pb-setup-state="none"]')).to_have_count(1)
    expect(ui_page.locator(PANEL)).to_have_count(0)

    ui_page.locator('[data-pb="shell-job"]').click()
    expect(ui_page.locator(PANEL)).to_have_count(1)
    expect(ui_page.locator('[data-pb-setup-state="proposed"]')).to_have_count(1)
    # the shell permission is SHOWN, not withheld (option (c) was declined), and pre-ticked
    shell = ui_page.locator('[data-pb-setup="permissions:shell"]')
    expect(shell).to_have_count(1)
    expect(shell).to_be_checked()
    for item in ("rules:ask-policy", "rules:verify-independently",
                 f"workdir:{workdir}", f"fs_write_roots:{workdir}"):
        box = ui_page.locator(f'[data-pb-setup="{item}"]')
        expect(box).to_have_count(1)
        expect(box).to_be_checked()
    expect(ui_page.locator(ITEM)).to_have_count(5)
    expect(ui_page.locator(".pb-setup-note")).to_contain_text(
        "shell is the permission this playbook is about")
    expect(ui_page.locator(".pb-setup-state")).to_have_text(
        "nothing is applied yet — these take effect when you confirm")
    expect(ui_page.locator(CONFIRM)).to_have_count(1)
    expect(ui_page.locator(CONFIRM)).to_be_enabled()


def test_an_unanswered_setup_holds_the_start(ui, ui_page):
    """Started past an unread panel, the conversation would lack the access its playbook presumes:
    no conversation is made and the panel names the two answers."""
    _only_playbook(ui, ui.tmp / "proj")
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    ui_page.locator('[data-pb="shell-job"]').click()
    before = sorted(p.name for p in ui.conversations.glob("*"))
    ui_page.get_by_role("button", name="start conversation").click()
    expect(ui_page.locator('[data-pb-setup-state="unanswered"]')).to_have_count(1)
    expect(ui_page.locator(".pb-setup-state")).to_contain_text("not started")
    expect(ui_page.locator(CONFIRM)).to_be_focused()
    assert sorted(p.name for p in ui.conversations.glob("*")) == before


def test_nothing_is_applied_when_the_setup_is_skipped(ui, ui_page):
    """The brief is still the playbook's, and no permission, rule or folder came with it: selecting
    one grants nothing."""
    workdir = ui.tmp / "proj"
    _only_playbook(ui, workdir)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    ui_page.locator('[data-pb="shell-job"]').click()
    expect(ui_page.locator('[data-pb-setup="permissions:shell"]')).to_be_checked()
    ui_page.locator(".pb-setup-skip").click()
    expect(ui_page.locator('[data-pb-setup-state="skipped"]')).to_have_count(1)
    expect(ui_page.locator(CONFIRM)).to_be_disabled()

    slug = _start(ui_page)                      # started WITHOUT clicking confirm
    cfg = _config(ui, slug)
    # the brief DID seed
    assert (cfg.get("playbook") or {}).get("slug") == "shell-job", cfg
    assert "shell" not in (cfg.get("permissions") or []), cfg
    assert "shell" not in ((cfg.get("capabilities") or {}).get("actions") or []), cfg
    # the project directory would be write root #1
    assert str(workdir) not in (cfg.get("fs_write_roots") or []), cfg
    assert str(workdir) not in (cfg.get("fs_read_roots") or []), cfg
    for rule in ("verify-independently",):      # a rule the conversation default does not hold
        assert rule not in (cfg.get("rules") or []), cfg


def test_deselecting_the_playbook_cancels_the_proposal(ui, ui_page):
    """A setup confirmed and then left behind with its playbook applies nothing either."""
    workdir = ui.tmp / "proj"
    _only_playbook(ui, workdir)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    ui_page.locator('[data-pb="shell-job"]').click()
    expect(ui_page.locator(CONFIRM)).to_have_count(1)
    ui_page.locator(CONFIRM).click()                      # confirmed, then cancelled
    expect(ui_page.locator('[data-pb-setup-state="confirmed"]')).to_have_count(1)

    ui_page.locator(".pb-fresh").click()
    expect(ui_page.locator('[data-pb-setup-state="none"]')).to_have_count(1)
    expect(ui_page.locator(PANEL)).to_have_count(0)

    ui_page.locator(".conv-new textarea").fill("just a plain conversation")
    slug = _start(ui_page)
    cfg = _config(ui, slug)
    assert "shell" not in (cfg.get("permissions") or []), cfg
    assert str(workdir) not in (cfg.get("fs_write_roots") or []), cfg
    assert not cfg.get("playbook"), cfg


def test_confirming_applies_the_ticked_settings_and_leaves_an_unticked_one_out(ui, ui_page):
    """The unticked field is a READ root, because the project directory becomes a write root by a
    rule of its own. The capability the shell needs is raised by the server from the permission."""
    workdir, readdir = ui.tmp / "proj", ui.tmp / "refs"
    _only_playbook(ui, workdir, readdir)
    ui_page.goto(f"{ui.url}/#/conversations")
    open_playbooks(ui_page)
    ui_page.locator('[data-pb="shell-job"]').click()
    box = ui_page.locator(f'[data-pb-setup="fs_read_roots:{readdir}"]')
    expect(box).to_have_count(1)
    expect(box).to_be_checked()                     # proposed, like every other field …
    box.uncheck()                                   # … and refusable, which is the point
    expect(box).not_to_be_checked()

    confirm = ui_page.locator(CONFIRM)
    confirm.click()
    expect(ui_page.locator('[data-pb-setup-state="confirmed"]')).to_have_count(1)
    expect(confirm).to_be_disabled()                # one confirmation, not a repeatable apply
    expect(confirm).to_have_text("✓ setup confirmed")

    slug = _start(ui_page)
    cfg = _config(ui, slug)
    assert "shell" in (cfg.get("permissions") or []), cfg
    assert "shell" in ((cfg.get("capabilities") or {}).get("actions") or []), cfg
    assert "ask-policy" in (cfg.get("rules") or []), cfg
    assert "verify-independently" in (cfg.get("rules") or []), cfg
    # the project directory IS write root #1: a conversation's config has no `workdir` key
    assert (cfg.get("fs_write_roots") or [])[:1] == [str(workdir)], cfg
    # the unticked field: nothing else in this flow would add a read root
    assert str(readdir) not in (cfg.get("fs_read_roots") or []), cfg
    assert (cfg.get("connections") or {}) == {}, cfg     # no account was ever offered
