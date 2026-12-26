"""What the run page keeps up with while its run works, and what its controls hold on to."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from playwright.sync_api import expect

from rsched.core.paths import append_jsonl, atomic_write_json, read_json
from ui_helpers import RUN_MENU, held_requests, open_menu, round_trip, until

TS = "20260715-150000"
RUN = f"uir:{TS}"


def _observe(run_dir: Path, turn: int, text: str) -> None:
    append_jsonl(run_dir / "transcript.jsonl", {"type": "observation", "turn": turn, "payload": {
        "kind": "util", "name": "note", "exit": 0, "stdout": text}})


def _set_status(run_dir: Path, **changes) -> None:
    status = read_json(run_dir / "status.json")
    atomic_write_json(run_dir / "status.json", {**status, **changes})


def _child(run_dir: Path, n: int) -> Path:
    child = run_dir / "sub" / str(n)
    child.mkdir(parents=True)
    return child


@pytest.mark.parametrize("folder", ["reports", "output"])
def test_a_deliverable_written_mid_run_appears_in_the_rail(ui, ui_page, folder):
    """The artifact panel lists artifacts/, reports/ and output/: a write into any of them
    refreshes it while the run works, not only once it has ended."""
    run_dir = ui.seed_run("uir", TS, "running")
    ui_page.goto(f"{ui.url}/#/run/{RUN}")
    panel = ui_page.locator(".art-list")
    expect(panel).to_contain_text("No artifacts yet")
    expect(ui_page.locator(".stream-status.live")).to_be_visible()

    target = ui.routine_dir("uir") / folder
    target.mkdir()
    (target / "findings.md").write_text("# findings", encoding="utf-8")
    append_jsonl(run_dir / "transcript.jsonl", {"type": "observation", "turn": 1, "payload": {
        "kind": "write_file", "path": f"{folder}/findings.md", "bytes": 10}})
    expect(panel.locator(".art-item", has_text="findings.md")).to_be_visible()


def test_only_a_routines_run_offers_an_editable_recipe(ui, ui_page):
    """The server refuses a recipe edit for any other home, so the box is not offered there."""
    ui.seed_run("conv", TS, "finished", home=ui.conversations, summary="done")
    ui_page.goto(f"{ui.url}/#/run/conv:{TS}")
    expect(ui_page.locator(".kicker")).to_have_text("conversation / conv")
    expect(ui_page.locator('textarea[placeholder="message… (continues this run)"]')).to_be_visible()
    expect(ui_page.get_by_label("editable recipe")).to_be_hidden()


def test_a_second_ctrl_enter_does_not_send_the_message_twice(ui, ui_page):
    ui.seed_run("uir", TS, "running")
    pattern = f"**/api/runs/{RUN}/inject"
    ui_page.goto(f"{ui.url}/#/run/{RUN}")
    with held_requests(ui_page, pattern) as held:
        box = ui_page.locator('textarea[placeholder="inject a message into the run…"]')
        box.fill("look at the second table")
        box.press("Control+Enter")
        until(lambda: held, what="the message to be sent", page=ui_page)
        box.press("Control+Enter")
        round_trip(ui_page)
        sent = len(held)
    assert sent == 1, f"one message was sent {sent} times"
    expect(box).to_have_value("")


def test_a_childs_late_page_does_not_land_in_the_child_opened_after_it(ui, ui_page):
    run_dir = ui.seed_run("uir", TS, "running")
    for n in (1, 2):
        _observe(_child(run_dir, n), 1, f"words of child {n}")
    pattern = f"**/api/runs/{RUN}/transcript?sub=1&offset=0"
    with held_requests(ui_page, pattern) as held:
        ui_page.goto(f"{ui.url}/#/run/{RUN}")
        tabs = ui_page.locator(".subbar")
        tabs.get_by_role("button", name="#1 sub 1").click()
        until(lambda: held, what="the first child's page", page=ui_page)
        tabs.get_by_role("button", name="#2 sub 2").click()
        shown = ui_page.locator(".run-main .transcript:visible")
        expect(shown).to_contain_text("words of child 2")
    round_trip(ui_page)
    expect(shown).not_to_contain_text("words of child 1")


def test_a_slow_child_read_is_not_overtaken_by_its_own_poll(ui, ui_page):
    """Two reads from one offset would show the same rows twice."""
    run_dir = ui.seed_run("uir", TS, "running")
    _observe(_child(run_dir, 1), 1, "said once")
    pattern = f"**/api/runs/{RUN}/transcript?sub=1&offset=0"
    with held_requests(ui_page, pattern) as held:
        ui_page.clock.install()
        ui_page.goto(f"{ui.url}/#/run/{RUN}?sub=1")
        until(lambda: held, what="the child's page", page=ui_page)
        ui_page.clock.run_for(3500)              # past the child's 3 s poll
        round_trip(ui_page)
    rows = ui_page.locator(".run-main .transcript:visible .turn")
    expect(rows).to_have_count(1)
    round_trip(ui_page)
    expect(rows).to_have_count(1)


def test_a_childs_last_rows_are_read_after_the_run_ended(ui, ui_page):
    run_dir = ui.seed_run("uir", TS, "running")
    child = _child(run_dir, 1)
    _observe(child, 1, "early words")
    ui_page.goto(f"{ui.url}/#/run/{RUN}?sub=1")
    shown = ui_page.locator(".run-main .transcript:visible")
    expect(shown).to_contain_text("early words")
    _observe(child, 2, "last words")
    _set_status(run_dir, state="finished")
    expect(ui_page.locator(".run-state")).to_have_text("finished")
    expect(shown).to_contain_text("last words")


def test_a_model_chosen_and_not_sent_survives_the_runs_next_phase(ui, ui_page):
    """Every state event names the run's model, and none of them may undo the reader's choice."""
    def catalog(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps({
            "models": [{"name": "slow"}, {"name": "fast"}], "effort_levels": ["low", "high"]}))
    ui_page.route("**/api/settings/models", catalog)
    run_dir = ui.seed_run("uir", TS, "running")
    _set_status(run_dir, model="slow")
    ui_page.goto(f"{ui.url}/#/run/{RUN}")
    open_menu(ui_page, RUN_MENU)
    ui_page.locator(".more-pop details", has_text="switch model / effort").locator("summary").click()
    model = ui_page.locator('select[aria-label="main model"]')
    model.select_option("fast")

    _set_status(run_dir, model="slow", phase="write", usage={"in": 7777, "out": 4})
    expect(ui_page.locator(".run-details")).to_contain_text("7.8k in")
    expect(model).to_have_value("fast")
