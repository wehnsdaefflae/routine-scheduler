"""A branch from its fork to its hand-back, as the person does it: a reply's own control forks the
conversation at that reply, the branch names where it came from, and its result goes back to the
parent without touching the parent's transcript."""

from __future__ import annotations

import json

import yaml
from playwright.sync_api import expect

from conversation_page import REPLY_EVENTS, RUN_TS, reply, with_a_reply

HANDED = "option B wins, because of the cost curve"


def _fork(page, slug: str, *, name: str = "", instruction: str = "") -> None:
    """Fork at the reply through its own control and the one dialog it opens, and arrive on the
    branch. A field left out keeps what the dialog offers."""
    reply(page).locator(".branch-from").click()
    dialog = page.locator(".modal-overlay")
    expect(dialog).to_be_visible()
    if name:
        dialog.locator(".fork-form input").fill(name)
    if instruction:
        dialog.locator(".fork-form textarea").fill(instruction)
    dialog.get_by_role("button", name="branch", exact=True).click()
    page.wait_for_url(f"**/conversations/{slug}-b1")


def _messages(home) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in (home / "inbox").glob("msg-*.json")]


def test_forking_at_a_reply_opens_a_branch_that_says_where_it_came_from(ui, ui_page):
    """The fork point is the reply's own turn, so nobody types a number. The branch has the history
    through that turn and not the finish after it, and the parent's transcript is untouched: that is
    why a fork copies."""
    slug, home = with_a_reply(ui, ui_page)
    expect(reply(ui_page).locator(".branch-from")).to_have_attribute("data-branch-turn", "2")
    _fork(ui_page, slug)
    head = ui_page.locator(".conv-head-row").first
    expect(head).to_contain_text("branched from")
    expect(head).to_contain_text("at turn 2")

    branch_run = next((ui.conversations / f"{slug}-b1" / "runs").iterdir())
    kinds = [json.loads(line)["type"] for line in
             (branch_run / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
    assert kinds == ["header", *["assistant_action", "observation"] * 2]
    parent = (home / "runs" / RUN_TS / "transcript.jsonl").read_text(encoding="utf-8")
    assert parent.count("\n") == len(REPLY_EVENTS)


def test_the_parent_names_its_branch_and_offers_no_hand_back(ui, ui_page):
    """A hand-back needs a parent. The header has no fork button either: forking is an act on one
    reply."""
    slug, _home = with_a_reply(ui, ui_page)
    _fork(ui_page, slug)
    ui_page.goto(f"{ui.url}/#/conversations/{slug}")
    head = ui_page.locator(".conv-head-row").first
    expect(head).to_contain_text("1 branch")
    expect(ui_page.get_by_role("button", name="↩ hand back")).to_be_hidden()
    expect(head.get_by_role("button", name="⑂ branch")).to_have_count(0)
    expect(ui_page.locator(".msg.assistant .branch-from")).to_have_count(1)


def test_handing_back_delivers_the_summary_and_the_files_to_the_parent(ui, ui_page):
    """The parent gets the words, is told that nothing was merged, and has the branch's artifacts in
    a folder of their own."""
    slug, home = with_a_reply(ui, ui_page)
    _fork(ui_page, slug)
    artifacts = ui.conversations / f"{slug}-b1" / "artifacts"
    artifacts.mkdir(exist_ok=True)
    (artifacts / "verdict.md").write_text("option B wins", encoding="utf-8")

    ui_page.get_by_role("button", name="↩ hand back").click()
    dialog = ui_page.locator(".modal-overlay")
    dialog.locator("input").fill(HANDED)
    dialog.get_by_role("button", name="ok").click()
    expect(ui_page.locator("#toast")).to_contain_text("handed back")
    [message] = _messages(home)
    assert HANDED in message["text"]
    assert "not a merge" in message["text"]
    landed = home / "artifacts" / f"from-branch-{slug}-b1" / "verdict.md"
    assert landed.read_text(encoding="utf-8") == "option B wins"


def test_a_live_reply_refuses_the_fork_before_it_asks_anything(ui, ui_page):
    """The transcript is still growing, so there is no settled turn to fork at: the reason comes
    instead of the dialog."""
    slug, _home = with_a_reply(ui, ui_page, state="running")
    reply(ui_page).locator(".branch-from").click()
    expect(ui_page.locator("#toast")).to_contain_text("mid-reply")
    expect(ui_page.locator(".modal-overlay")).to_have_count(0)
    assert not (ui.conversations / f"{slug}-b1").exists()


def test_one_dialog_asks_for_a_name_and_an_optional_instruction(ui, ui_page):
    """Forking and saying what the branch is for are one intention. The name is offered from the
    parent's title, the instruction is never guessed, and the dialog says what leaving it empty
    does."""
    with_a_reply(ui, ui_page)
    title = ui_page.locator(".conv-h1").first.inner_text().strip()
    assert title, "the conversation has no title to offer"
    reply(ui_page).locator(".branch-from").click()
    dialog = ui_page.locator(".modal-overlay")
    expect(dialog.locator(".fork-form input")).to_have_value(f"{title} (branch)")
    box = dialog.locator(".fork-form textarea")
    expect(box).to_have_value("")
    assert "optional" in (box.get_attribute("placeholder") or "")
    expect(dialog.locator(".fork-hint")).to_contain_text("leave it empty")
    dialog.get_by_role("button", name="cancel", exact=True).click()
    expect(dialog).to_have_count(0)


def test_an_instruction_starts_the_branch_at_once(ui, ui_page):
    """The typed instruction is the branch's first message, filed like any message a person types,
    so the branch is working when he arrives. The name he typed is its own."""
    slug, _home = with_a_reply(ui, ui_page)
    _fork(ui_page, slug, name="Cost curve", instruction="Cost out option B over three years.")
    expect(ui_page.locator("#toast")).to_contain_text("working on your instruction")
    branch = ui.conversations / f"{slug}-b1"
    [message] = _messages(branch)
    assert message["text"] == "Cost out option B over three years."
    assert message["via"] == "conversation"
    config = yaml.safe_load((branch / "routine.yaml").read_text(encoding="utf-8"))
    assert config["name"] == "Cost curve"


def test_an_empty_instruction_leaves_the_branch_waiting(ui, ui_page):
    """Nothing is queued and nothing is started until the person says something."""
    slug, _home = with_a_reply(ui, ui_page)
    _fork(ui_page, slug)
    expect(ui_page.locator("#toast")).to_contain_text("opening the branch")
    assert _messages(ui.conversations / f"{slug}-b1") == []
