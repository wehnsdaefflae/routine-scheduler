"""Opening a conversation replays its whole transcript, and the rail reads its lists once for that
burst and not once per event, while a live write still reaches it."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from conversation_page import HEADER, finish_event, reply, seed_transcript
from rsched.core.paths import append_jsonl
from ui_helpers import round_trip, start_conversation, watch_requests

BURST = 12
COALESCE_MS = 1600      # past the window in which a burst becomes one read


def _writes() -> list[dict]:
    return [{"type": "observation", "turn": i + 1, "payload": {
        "kind": "write_file", "path": f"artifacts/note-{i}.md", "bytes": 9}} for i in range(BURST)]


def _child_runs() -> list[dict]:
    """The action first: a child run's start carries no turn of its own, and the row links to one."""
    return [event for n in range(1, BURST + 1) for event in (
        {"ts": "2026-07-15T10:02:29+00:00", "type": "assistant_action", "turn": n,
         "payload": {"kind": "child", "say": f"starting child-{n}"}},
        {"ts": "2026-07-15T10:02:30+00:00", "type": "child_start", "payload": {
            "n": n, "label": f"child-{n}", "workflow": "general-task", "mode": "parallel",
            "depth": 1, "budget": {"turns": 20, "tokens": 0}}},
        {"ts": "2026-07-15T10:09:00+00:00", "type": "child_end", "payload": {
            "n": n, "label": f"child-{n}", "mode": "parallel", "status": "ok", "turns": 7,
            "summary": "done"}})]


#: What is replayed, the read it feeds, and the last row that read puts on the page.
REPLAYS = {
    "artifact writes": (_writes, r"/artifacts$", ".art-item", f"note-{BURST - 1}.md"),
    "child runs": (_child_runs, r"/tree$", ".sr-row", f"child-{BURST}"),
}


@pytest.mark.parametrize("what", REPLAYS)
def test_a_replayed_history_costs_one_read_and_not_one_per_event(ui, ui_page, what):
    """The whole burst adds ONE read to those the view makes as it opens. The run is over, so
    nothing polls beside that, and the page's clock passes the window."""
    events, read, row, last = REPLAYS[what]
    _slug, home = start_conversation(ui, ui_page, "Write me many reports.")
    for i in range(BURST):
        (home / "artifacts").mkdir(exist_ok=True)
        (home / "artifacts" / f"note-{i}.md").write_text(f"# note {i}", encoding="utf-8")
    seed_transcript(home, [HEADER, *events(), finish_event()], turn=BURST)
    ui_page.clock.install()
    reads = watch_requests(ui_page, re.compile(read))
    ui_page.reload()
    expect(ui_page.locator(row, has_text=last)).to_be_visible()
    reply(ui_page)                        # the end of the replay
    ui_page.clock.run_for(COALESCE_MS)
    round_trip(ui_page)
    # the mount, the ended run as the page and then as its stream states it, and the burst
    assert len(reads) <= 4, reads


def test_a_live_write_still_reaches_the_panel(ui, ui_page):
    """Reading once per burst must not cost the panel its liveness."""
    _slug, home = start_conversation(ui, ui_page, "Write me a report.")
    run_dir = seed_transcript(home, [HEADER], state="running")
    ui_page.reload()
    expect(ui_page.locator(".art-list")).to_contain_text("No artifacts yet")
    (home / "reports").mkdir(exist_ok=True)
    (home / "reports" / "late.md").write_text("# late", encoding="utf-8")
    append_jsonl(run_dir / "transcript.jsonl", {"type": "observation", "turn": 1, "payload": {
        "kind": "write_file", "path": "reports/late.md", "bytes": 6}})
    expect(ui_page.locator(".art-list .art-item", has_text="late.md")).to_be_visible()
