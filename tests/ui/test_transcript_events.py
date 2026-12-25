"""Event shapes the transcript renderer had no branch for, against the REAL console."""

from __future__ import annotations

import json
import re

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

EVENTS = [
    {"type": "header", "run_id": "uir:20260905-120000"},
    {"type": "assistant_action", "turn": 1,
     "payload": {"kind": "util", "name": "fs-ops", "args": ["mv", "a", "b"],
                 "say": "moving it",
                 "remind": {"op": "add", "regex": "^util:fs-ops mv ",
                            "description": "it overwrites the destination", "scope": "local"},
                 "remind_feedback": {"id": "rem-mv", "label": "would_have"}}},
    {"type": "observation", "turn": 1,
     "payload": {"kind": "reminder_hold", "action": "util:fs-ops mv a b",
                 "reminders": [{"id": "rem-mv", "scope": "local",
                                "description": "it overwrites the destination"}]}},
    {"type": "observation", "turn": 2,
     "payload": {"kind": "assist_hold", "action": "write_file path=/repo/x",
                 "lines": ["commit a checkpoint before the first edit"]}},
    {"type": "observation", "turn": 3,
     "payload": {"kind": "finish", "rejected": True,
                 "accounting": {"missing": ["d2", "g1"], "bare": ["d1"],
                                "refused": ["g2: an outcome only the operator judges"]}}},
    {"type": "observation", "turn": 4,
     "payload": {"kind": "finish", "rejected": True, "claims_unsupported": ["d3"]}},
    {"type": "compaction", "turn": 5,
     "payload": {"background": True, "mode": "llm-history", "elided_messages": 30,
                 "history_files": 7}},
    {"type": "compaction", "turn": 6,
     "payload": {"background": True, "archival_abandoned": True, "elided_messages": 12}},
    {"type": "stopping_update",
     "payload": {"met": ["g1"], "judged": {"d1": "met", "g1": "met"},
                 "run_id": "uir:20260905-120000", "disputed": ["g1"]}},
    {"type": "stopping_update",
     "payload": {"goal_reached": True, "run_id": "uir:20260905-120000", "proposal": "p1"}},
    {"type": "stages_skipped",
     "payload": {"declared": ["gather", "draft", "send"], "entered": ["draft"],
                 "skipped": ["gather", "send"], "run_id": "uir:20260905-120000"}},
    # calls the secret gate stopped before they ran: no exit code exists (it read
    # "frob → exit undefined"); a pending request names its secrets, a declined one counts them
    {"type": "observation", "turn": 7,
     "payload": {"kind": "util", "name": "frob", "pending_secrets": ["FOO_KEY"],
                 "pending_approval": True, "qid": "q-x", "dialog": True,
                 "user_message": "why does it need this key?"}},
    {"type": "observation", "turn": 8,
     "payload": {"kind": "script", "name": "tool", "declined_secrets": ["A_KEY", "B_KEY"]}},
    # The escalation ladder's four shapes (engine/oversight/ladder.py). Three are its own event types,
    # which had NO renderer and were therefore dropped by add() — an oversight mechanism whose
    # records the page cannot show is not auditable. The fourth is the directive's PROSE, which
    # arrives as an ordinary `user_injection` on the `oversight` channel and read as the
    # operator speaking: a reader could not tell who had redirected the run.
    {"type": "oversight_dispatch", "turn": 9,
     "payload": {"rung": 1, "reason": "repeated_failure", "turn": 9, "since_turn": 1,
                 "oversight_turns": 11}},
    {"type": "oversight_directive", "turn": 9,
     "payload": {"rung": 1, "verdict": "off_track", "disposition": "redirect",
                 "next_rung_in": 6, "next_look": "whether the gate verdict was read back"}},
    {"type": "user_injection", "turn": 9,
     "payload": {"text": "OVERSIGHT DIRECTIVE (rung 1) — verdict: off_track · disposition: "
                         "redirect\n- stop re-reading the same file and gate what you have",
                 "via": "oversight", "source": "rung-1"}},
    {"type": "oversight_skipped", "turn": 10,
     "payload": {"rung": 2, "reason": "the supervise-a-run pattern is not in the library"}},
    {"type": "oversight_no_directive", "turn": 11,
     "payload": {"rung": 2, "status": "failed"}},
    # the operator speaking, on no special channel — the contrast the rung's label needs to be
    # worth anything: the channel DISTINGUISHES, it does not relabel every injection
    {"type": "user_injection", "turn": 12,
     "payload": {"text": "ignore the first half, the second one is what I meant"}},
    # A BATCH ask (D212): one action, one dispatch, N decision records. The row has to COUNT
    # them — rendered as the singular "filed as deferred" it would tell the operator one card
    # is waiting on his Decisions page while three are. The payload is the engine's own
    # (engine/asks/batch.py `handle`: the batch id, `count` = len(filed), `blocking` = how many
    # of the filed records are classed blocking).
    {"type": "assistant_action", "turn": 13,
     "payload": {"kind": "ask_user", "say": "three things I cannot settle myself",
                 "questions": [{"question": "Which folder do the invoices live in?"},
                               {"question": "Keep the Tuesday slot?"},
                               {"question": "May I read the project folder?",
                                "request": "fs-read:~/project"}]}},
    {"type": "observation", "turn": 13,
     "payload": {"kind": "ask_user", "batch": "qb-20260905-120000-13", "mode": "deferred",
                 "count": 3, "blocking": 1, "filed": []}},
    # the SINGULAR ask, for the contrast: one question really is one record
    {"type": "assistant_action", "turn": 14,
     "payload": {"kind": "ask_user", "say": "one thing", "question": "Ship it?"}},
    {"type": "observation", "turn": 14, "payload": {"kind": "ask_user"}},
    # a wait that ENDED on a background call's landing (engine/children/wait.py): no child finished,
    # so without the handle the row read "nothing new finished" about the one thing that did
    {"type": "assistant_action", "turn": 15, "payload": {"kind": "wait", "say": "the gate"}},
    {"type": "observation", "turn": 15,
     "payload": {"kind": "wait", "timed_out": False, "finished": [], "still_running": [],
                 "background_landed": ["bg3"]}},
]


def _seed(ui, ts="20260905-120000"):
    run_dir = ui.seed_run("uir", ts, "finished", summary="done")
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in EVENTS), encoding="utf-8")
    return ts


def test_the_transcript_renders_every_event_shape_in_words(ui, ui_page):
    ts = _seed(ui)
    ui_page.set_viewport_size({"width": 1400, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
    expect(ui_page.locator(".turn").first).to_be_visible()
    # text_content, not inner_text: an observation body sits inside a collapsed <details>
    # and Chrome's innerText drops what is not rendered. What is asserted here is what the
    # renderer PRODUCED — one click away is still on the page.
    body = ui_page.locator("#view").text_content()

    # the two holds say what was held and how to proceed, in prose
    assert "HELD" in body and "util:fs-ops mv a b" in body
    assert "it overwrites the destination" in body
    assert "commit a checkpoint before the first edit" in body
    assert '{"kind": "reminder_hold"' not in body        # not the raw payload

    # each finish rung is named for what it actually was
    assert "the accounting is incomplete: no verdict for d2, g1 · no note behind d1" in body
    assert "g2: an outcome only the operator judges" in body
    assert 'does not support the "met" claim on d3' in body
    assert "fabrication guard" not in body

    # what the finish recorded and the finish line reached — in words
    assert "accounting: d1 met · g1 met · proved g1" in body
    assert "a check of the transcript disagreed on g1" in body
    assert "the finish line is reached" in body

    # a finish that stood with declared stages never entered (F521) — a notice, in words
    assert "stages skipped: gather, send (entered: draft)" in body

    # the background archive, landed and abandoned — neither prints a span it does not have
    assert "background archive landed: 30 messages" in body
    assert "background archive abandoned" in body
    assert "undefined" not in body
    assert "nothing elided this pass" not in body

    # the two side fields ride the turn beside the note pin instead of hiding in the json fold
    assert "^util:fs-ops mv " in body and "would_have" in body

    # a hold is once per run — per reply, in a conversation (engine/loop/guardscope.py)
    assert "one hold per action string per run — per reply, in a conversation" in body
    # a wait names the background call whose landing ended it
    assert "background call bg3 landed" in body
    # …and a reminder's is every action it matches: only the re-emit passes it
    assert "holds every other or later action it matches" in body

    # what the secret gate stopped: said in words, never as an exit code that does not exist
    assert "frob NOT run — secret exposure pending for FOO_KEY" in body
    assert "the user replied without deciding: why does it need this key?" in body
    assert "tool NOT run — secret exposure declined for 2 secrets" in body
    assert "A_KEY" not in body                     # a declined request is counted, not named

    # the escalation ladder's records — a rung's verdict, a skip's REASON, and a rung that
    # cost turns and said nothing. All three were dropped before they had renderers.
    assert "rung 1 fired at turn 9 (repeated_failure), judging turns 1–9 on 11 turns" in body
    assert "rung 1: off_track · redirect · next rung in 6 turns" in body
    assert "next look: whether the gate verdict was read back" in body
    assert "oversight rung 2 skipped: the supervise-a-run pattern is not in the library" in body
    assert "rung 2 handed back no directive (child failed)" in body


def test_a_batch_ask_row_counts_its_records_instead_of_reading_as_one(ui, ui_page):
    """F776 — the batched `ask_user` row, in the real browser."""
    ts = _seed(ui)
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
    expect(ui_page.locator(".turn").first).to_be_visible()

    rows = ui_page.locator(".turn", has=ui_page.locator(".act >> text=ask_user"))
    batch = rows.nth(0)
    # the counted row: how many records, and how many of them are classed blocking
    assert "3 questions filed as one batch (1 blocking)" in batch.text_content()
    # …and NOT the singular line, the fallthrough this row must never reach
    assert "filed as deferred" not in batch.text_content(), batch.text_content()
    assert "undefined" not in batch.text_content()

    # the contrast: a single question really is the singular line
    assert "filed as deferred" in rows.nth(1).text_content()


def test_an_oversight_directive_is_not_shown_as_the_operator_speaking(ui, ui_page):
    """A rung's directive binds the run it supervises, which no other child's output does — and
    it reaches the worker through the SAME `user_injection` event the operator's own messages
    use (engine/oversight/ladder.py files it via the `oversight` channel). Before the channel rode the
    event payload, the page labelled it "📨 user:" and a reader could not tell whether the
    operator or a rung above had redirected the run. The DIRECTIVE is what is asserted here, in
    the words the page shows, not the attribute pointing at it."""
    ts = _seed(ui, ts="20260905-140000")
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
    expect(ui_page.locator(".turn").first).to_be_visible()

    directive = ui_page.locator(".ev.injection.oversight")
    expect(directive).to_have_count(1)
    shown = directive.text_content()
    assert "oversight directive (rung-1)" in shown
    assert "stop re-reading the same file and gate what you have" in shown
    assert "\U0001F4E8 user" not in shown          # NOT the operator, and never labelled so

    # and an ordinary injection keeps its own label — the channel distinguishes, it does not
    # relabel everything (the attachment test's message has no `via`)
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
    plain = ui_page.locator(".ev.injection:not(.oversight)")
    assert plain.count() == 0 or "\U0001F4E8 user" in plain.first.text_content()


# A file that runs script when it is opened as a page. Served with its own type (image/svg+xml,
# text/html), fetched with the token, and handed to the browser as a blob — whose URL carries the
# CONSOLE's origin, so opened as a top-level page it would run as the console.
ACTIVE_FILES = {
    "attachments/look.svg": '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
                            '<script>window.ran = localStorage.getItem("rsched_token")</script>'
                            '<rect width="24" height="24" fill="red"/></svg>',
    "attachments/page.html": '<!doctype html><script>'
                             'window.ran = localStorage.getItem("rsched_token")</script><p>hi</p>',
}


def test_an_attachment_that_could_run_script_opens_sandboxed(ui, ui_page):
    """A message attachment opens full-size in a tab of its own. As a blob that tab is the
    console's own origin, and the console has no other wall: an SVG or HTML file a person
    attached — one saved from a web page, say — read the operator token out of localStorage the
    moment it was opened. Such a file opens through components/files/blob-tab.js, the console's one rule
    for new tabs, inside a sandboxed frame whose origin is opaque; its thumbnail still SHOWS an
    SVG, since an <img> runs no script."""
    ts = "20260905-130000"
    run_dir = ui.seed_run("uir", ts, "finished", summary="done")
    for rel, text in ACTIVE_FILES.items():
        path = ui.routines / "uir" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    event = {"type": "user_injection",
             "payload": {"text": "what do these do?", "attachments": list(ACTIVE_FILES)}}
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")

    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
    thumb = ui_page.locator(".att-thumb")
    expect(thumb).to_have_attribute("src", re.compile(r"^blob:"))
    for opener in (thumb, ui_page.locator(".att-file", has_text="page.html")):
        with ui_page.context.expect_page() as info:
            opener.click()
        tab = info.value
        tab.wait_for_load_state()
        expect(tab.locator('iframe[sandbox="allow-scripts"]')).to_have_count(1)
        tab.wait_for_timeout(300)                     # the framed file's script has run
        for frame in tab.frames:
            try:
                ran = frame.evaluate("() => window.ran ?? null")
            except PlaywrightError:                   # a frame mid-navigation says nothing
                continue
            assert ran is None, "the file read the operator token"
        tab.close()


# One payload per type, holding only what its renderer cannot do without: the rest must fall back.
MINIMAL = {
    "header": {}, "assistant_action": {"kind": "shell", "command": "ls"},
    "observation": {"kind": "shell", "exit": 0},
    "question": {"question": "Which one?", "mode": "deferred"},
    "answer": {"text": "the first", "source": "web"}, "user_injection": {"text": "go on"},
    "child_start": {"n": 1, "label": "c", "workflow": "w", "depth": 1},
    "child_end": {"n": 1, "label": "c", "status": "ok", "turns": 2},
    "error": {"where": "schema", "message": "no kind"}, "refusal": {"where": "main"},
    "finish": {"status": "ok", "summary": "done"},
}


def test_every_event_type_adds_to_the_transcript_and_an_unknown_one_breaks_nothing(ui, ui_page):
    """The renderer is the web reader of `EVENT_TYPES`: each type leaves something a person can
    see. A type written by a newer engine adds nothing, and the events after it still render."""
    from rsched.runs.transcript import EVENT_TYPES

    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    events = [{"type": t, "turn": 1, "run_id": "uir:1", "payload": MINIMAL.get(t, {})}
              for t in EVENT_TYPES]
    texts = ui_page.evaluate("""async (events) => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      return events.map((ev) => {
        const box = document.createElement('div');
        document.body.append(box);
        const t = createTranscript(box);
        t.add({type: 'from_a_newer_engine', payload: {x: 1}});
        const before = box.textContent;
        t.add(ev);
        return [ev.type, before, box.textContent];
      });
    }""", events)
    for kind, before, after in texts:
        assert before == "", f"an unknown type rendered {before!r}"
        assert after.strip(), f"{kind} adds nothing to the page"
        assert "undefined" not in after, (kind, after)


def test_an_unfolded_child_reads_its_last_events_and_its_rows_name_it(ui, ui_page):
    """A child's conversation is kept current while the run is live. What it wrote between the
    last read and the run's end must still arrive, and a row in it is addressed as the CHILD's
    turn: child and parent both number their turns from 1."""
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); box.id = 'childfold'; document.body.append(box);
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
    child = ui_page.locator("#childfold .subtranscript")
    expect(child).to_contain_text("the first thing")
    ui_page.evaluate("""() => {
      window.live = false;
      window.childEvents.push({type: 'finish', payload: {status: 'ok', summary: 'the last word'}});
    }""")
    expect(child).to_contain_text("the last word", timeout=10_000)
    ui_page.wait_for_timeout(3500)                       # the one read after the end was seen
    reads = ui_page.evaluate("window.childReads")
    ui_page.wait_for_timeout(3500)
    assert ui_page.evaluate("window.childReads") == reads, "an ended run is still polled"

    ui_page.evaluate("document.querySelector('#childfold .row-bug').click()")
    assert "run uir:20260905-120000, child run 2, turn 1 (shell)" in ui_page.locator(
        ".bug-box").input_value()
