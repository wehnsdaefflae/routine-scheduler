"""A child run in its parent's transcript: rows that say what started and how, and a fold that holds
the child's own conversation for as long as it lives."""

from __future__ import annotations

from playwright.sync_api import expect

from transcript_page import action, mount, observation
from ui_helpers import elapse

POLL_MS = 3000         # how often an unfolded child is read


def test_the_rows_of_a_child_say_what_happened_and_in_which_mode(ui, ui_page):
    """Sentences, never the payload they are made from."""
    turns = [
        ({"kind": "child", "prompt": "survey", "label": "survey"},
         {"kind": "child", "mode": "parallel", "n": 1, "label": "survey",
          "workflow": "general-task", "note": "", "running": 1}),
        ({"kind": "child", "mode": "sequential", "prompt": "build", "label": "build"},
         {"kind": "child", "mode": "sequential", "n": 2, "label": "build",
          "workflow": "general-task", "note": "", "started": True}),
        ({"kind": "child", "prompt": "x", "label": "x"},
         {"kind": "child", "mode": "parallel", "rejected": True, "label": "x",
          "reason": "the run is at its child-run cap"}),
        ({"kind": "children"},
         {"kind": "children", "count": 1, "rows": [
             {"n": 1, "label": "survey", "workflow": "general-task", "state": "running",
              "turns": 3, "elapsed_s": 12}]})]
    box = mount(ui, ui_page, [ev for turn, (asked, got) in enumerate(turns, start=1)
                              for ev in (action(turn, asked), observation(turn, got))])
    said = box.locator(".obs-collapse").all_text_contents()
    assert not [text for text in said if '"kind"' in text], said
    parallel, sequential, rejected, table = said
    assert 'child run #1 "survey" started' in parallel and "in parallel" in parallel
    assert 'child run #2 "build" started' in sequential and "sequentially" in sequential
    assert "child REJECTED: the run is at its child-run cap" in rejected
    assert '#1 "survey" [general-task] running · 3 turns · 12s' in table


def test_an_unfolded_child_is_read_to_its_end_and_its_rows_name_it(ui, ui_page):
    """What the child wrote between the last read and the run's end must still arrive, and then the
    reading stops. A row in it is addressed as the CHILD's turn: child and parent both count their
    turns from 1."""
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); box.id = 'rows'; document.body.append(box);
      window.live = true;
      window.childEvents = [{type: 'assistant_action', turn: 1,
                             payload: {kind: 'shell', command: 'ls', say: 'the first thing'}}];
      window.childReads = [];
      const t = createTranscript(box, { slug: 'uir', runId: 'uir:20260905-120000',
        isLive: () => window.live,
        loadSub: async (n, offset) => {
          window.childReads.push(n);
          return { events: window.childEvents.slice(offset), offset: window.childEvents.length };
        } });
      t.add({type: 'child_start', payload: {n: 2, label: 'c', workflow: 'w', depth: 1}});
      box.querySelector('details').open = true;
    }""")
    child = ui_page.locator("#rows .subtranscript")
    expect(child).to_contain_text("the first thing")
    ui_page.evaluate("""() => {
      window.childEvents.push({type: 'finish', payload: {status: 'ok', summary: 'the last word'}});
      window.live = false;
    }""")
    for _ in range(2):              # the read that is due, then the last one
        elapse(ui_page, POLL_MS)
    expect(child).to_contain_text("the last word")
    reads = ui_page.evaluate("window.childReads")
    assert set(reads) == {"2"}
    for _ in range(2):
        elapse(ui_page, POLL_MS)
    assert ui_page.evaluate("window.childReads") == reads, "an ended run is still polled"

    ui_page.evaluate("document.querySelector('#rows .row-bug').click()")
    assert "run uir:20260905-120000, child run 2, turn 1 (shell)" in ui_page.locator(
        ".bug-box").input_value()
