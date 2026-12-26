"""Detached tasks on a conversation's page (views/conversations/bg-tasks.js): started from the
composer without a reply, counted while they run, and read again only when a run of theirs starts or
ends."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import yaml
from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json
from ui_helpers import (
    bus_event,
    confirm_modal,
    held_requests,
    round_trip,
    start_conversation,
    until,
    watch_requests,
)

ASK = "Keep an eye on the archive."
TASK_PROMPT = "crawl the whole archive\nand summarise every page"


def _ts(seconds_ago: int) -> str:
    """A run's timestamp `seconds_ago` in the past, in UTC as every run's is."""
    return (datetime.now(UTC) - timedelta(seconds=seconds_ago)).strftime("%Y%m%d-%H%M%S")


def _task(ui, taskid, owner, *, state, ts, delivered=False):
    """A detached task on disk, owned by the conversation `owner`, with one run."""
    d = ui.tmp / "background" / taskid
    (d / "state").mkdir(parents=True, exist_ok=True)
    (d / "routine.yaml").write_text(yaml.safe_dump({
        "slug": taskid, "name": "crawl the archive", "enabled": True,
        "schedule": {"cron": "", "tz": "Europe/Berlin"},
        "workflow": {"library_slug": "general-task", "library_commit": ""},
        "owner": {"slug": owner, "dir": str(ui.conversations / owner)},
    }), encoding="utf-8")
    rd = d / "runs" / ts
    rd.mkdir(parents=True, exist_ok=True)
    atomic_write_json(rd / "status.json",
                      {"run_id": f"{taskid}:{ts}", "state": state, "pid": 999999,
                       "summary": "crawled 200 pages"})
    if delivered:
        atomic_write_json(d / "delivered.json", {"ts": "t", "state": state, "owner": owner})
    return d


def test_the_composer_starts_a_detached_task_and_the_rail_carries_it_at_once(ui, ui_page):
    """The box is the task's prompt and its first line the offered label. No reply is started:
    delegating a job is not asking the assistant something."""
    slug, _conv_dir = start_conversation(ui, ui_page, ASK)
    messages = watch_requests(ui_page, re.compile(r"/api/conversations/[^/]+/message"))
    ui_page.locator(".conv-composer textarea").fill(TASK_PROMPT)
    ui_page.get_by_role("button", name="⇥ background").click()

    # the one-field dialog, pre-filled with the prompt's first line
    label = ui_page.locator(".modal-overlay input")
    expect(label).to_have_value("crawl the whole archive")
    label.fill("archive crawl")
    confirm_modal(ui_page, "ok")

    card = ui_page.locator(".bg-task-card")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("archive crawl")
    expect(card.locator(".chip")).to_have_text("queued")
    # the box is empty and NO reply was started: the text became the task
    expect(ui_page.locator(".conv-composer textarea")).to_have_value("")
    assert messages == [], messages
    # …and the server really has the intent
    reqs = sorted((ui.tmp / "background" / ".requests").glob("*.json"))
    assert len(reqs) == 1, reqs
    body = json.loads(reqs[0].read_text(encoding="utf-8"))
    # a form field's line breaks arrive as CRLF, like those of any message
    assert body["prompt"] == TASK_PROMPT.replace("\n", "\r\n")
    assert body["label"] == "archive crawl"
    assert body["owner"]["slug"] == slug


def test_a_live_task_row_counts_the_time_it_has_been_running(ui, ui_page):
    """The count moves, which is what tells a live row from a stale one, and the row can be
    cancelled."""
    slug, _conv_dir = start_conversation(ui, ui_page, ASK)
    _task(ui, f"bg-{slug}-aaaa", slug, state="running", ts=_ts(12))
    ui_page.reload()

    elapsed = ui_page.locator(".bg-task-card .bg-task-elapsed")
    expect(elapsed).to_have_text(re.compile(r"^\d+s$"))
    first = elapsed.inner_text()
    expect(elapsed).not_to_have_text(first)
    expect(elapsed).to_have_text(re.compile(r"^\d+s$"))
    # a live task is cancellable and owes no delivery verdict yet
    expect(ui_page.locator(".bg-task-card .bg-cancel")).to_be_visible()
    expect(ui_page.locator(".bg-task-delivery")).to_have_count(0)


def test_a_delivery_reaches_the_rail_on_the_runs_own_event_with_its_files(ui, ui_page):
    """The task's own finish event refreshes the row: it says the result arrived, links the run, and
    opens each landed file in the artifacts panel."""
    slug, conv_dir = start_conversation(ui, ui_page, ASK)
    taskid = f"bg-{slug}-bbbb"
    ts = _ts(30)
    _task(ui, taskid, slug, state="running", ts=ts)
    ui_page.reload()
    expect(ui_page.locator(".bg-task-card .bg-task-elapsed")).to_be_visible()

    # the task finishes and the daemon hands its artefacts back
    _task(ui, taskid, slug, state="finished", ts=ts, delivered=True)
    landed = conv_dir / "artifacts" / f"from-bg-{taskid}"
    landed.mkdir(parents=True, exist_ok=True)
    (landed / "report.md").write_text("200 pages crawled", encoding="utf-8")
    bus_event(ui_page, "run_finished", run_id=f"{taskid}:{ts}")

    card = ui_page.locator(".bg-task-card")
    expect(card.locator(".bg-task-delivery")).to_have_text("delivered")
    expect(card.locator(f'a[href="#/run/{taskid}:{ts}"]')).to_have_count(1)
    chip = card.locator(".attach-chip")
    expect(chip).to_have_count(1)
    expect(chip).to_have_attribute("title", f"artifacts/from-bg-{taskid}/report.md")
    chip.click()
    expect(ui_page.locator(".art-viewer")).to_contain_text("200 pages crawled")


def test_a_finished_task_that_has_not_handed_back_says_so(ui, ui_page):
    """The hand-back is a later step than the run's end, and the one state of the two a reader can
    act on."""
    slug, _conv_dir = start_conversation(ui, ui_page, ASK)
    _task(ui, f"bg-{slug}-cccc", slug, state="finished", ts=_ts(90))
    ui_page.reload()

    expect(ui_page.locator(".bg-task-delivery")).to_have_text("awaiting delivery")
    expect(ui_page.locator(".bg-task-card .attach-chip")).to_have_count(0)


def test_an_event_during_a_read_gets_a_read_of_its_own(ui, ui_page):
    """The answer on its way may be older than the event: without a second read, a task that
    finished meanwhile would go on counting time."""
    slug, _conv_dir = start_conversation(ui, ui_page, ASK)
    taskid, ts = f"bg-{slug}-eeee", _ts(30)
    _task(ui, taskid, slug, state="running", ts=ts)
    ui_page.reload()
    expect(ui_page.locator(".bg-task-elapsed")).to_be_visible()
    round_trip(ui_page)                               # the mount's own reads are over
    with held_requests(ui_page, re.compile(r"/background$")) as held:
        bus_event(ui_page, "run_started", run_id=f"{taskid}:{ts}")
        until(lambda: held, what="the read of the start", page=ui_page)
        stale = held.pop()
        answer = stale.fetch()                        # it says: running
        _task(ui, taskid, slug, state="finished", ts=ts)
        bus_event(ui_page, "run_finished", run_id=f"{taskid}:{ts}")
        stale.fulfill(response=answer)
        until(lambda: held, what="the read owed to the finish", page=ui_page)
    expect(ui_page.locator(".bg-task-delivery")).to_have_text("awaiting delivery")


def test_a_read_that_lands_after_the_view_went_arms_no_clock(ui, ui_page):
    """The section's teardown has already run, so a clock armed by the late answer would never be
    stopped."""
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    armed = ui_page.evaluate("""async () => {
      const { createBackgroundTasks } =
        await import('/static/views/conversations/bg-tasks.js');
      const realFetch = window.fetch, realInterval = window.setInterval;
      let answer, clocks = 0, called;
      const asked = new Promise((resolve) => { called = resolve; });
      window.fetch = () => new Promise((resolve) => {
        answer = () => resolve(new Response(
          JSON.stringify([{ taskid: 'bg-c-1', state: 'running', label: 'x',
                            started: new Date().toISOString() }]),
          { headers: { 'content-type': 'application/json' } }));
        called();
      });
      window.setInterval = (fn, ms) => { if (ms === 1000) clocks += 1; return realInterval(fn, ms); };
      try {
        const tasks = createBackgroundTasks(document.createElement('div'),
          { slug: 'c', rail: { toggle() {} }, openArtifact() {} });
        const read = tasks.refresh();
        await asked;
        tasks.stop();
        answer();
        await read;
        return clocks;
      } finally { window.fetch = realFetch; window.setInterval = realInterval; }
    }""")
    assert armed == 0
