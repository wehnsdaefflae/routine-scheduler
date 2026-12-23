"""The Messages page (#/messages, the Items page renamed in D74): what the routines told you
(the SUMMARIES, which the page opens on since 0.294.0) and the system-maintenance
index — findings, decisions and reports as one filterable list, each card carrying its
status, origin and the changelog rows that addressed it, plus the whole self-audit inbox
queue ("waiting for the next run") and the note composer, whose message is a PLAIN user
message in the routine's inbox since D74 (no [AUDIT …] tag).
"""

import json
import re

from playwright.sync_api import expect

from helpers import seed_reports

from .helpers import seed_report

REPORT = {
    "schema": 1, "run_id": "self-audit:20260716-200000",
    "generated": "2026-07-16T20:00:00+00:00",
    "since": {"commit": "abc1234f", "window": "2 runs"},
    "summary": "F1 is carried this run; D1 awaits you.",
    "findings": [{"id": "F1", "severity": "problem", "title": "The thing is broken",
                  "detail": "Blocked on D1.", "evidence": ["src/rsched/engine/loop.py"]}],
    "decisions": [{"id": "D1", "status": "open", "title": "Pick a path",
                   "detail": "See F1 for the evidence.", "options": ["do it", "leave as-is"]}],
}

CHANGELOG = (
    '{"ts": "2026-07-15T09:00:00+00:00", "commit": "aaaa1111", "run_id": "self-audit:1", '
    '"summary": "0.90.0 \\u2014 F7 fixed the older thing"}\n'
    '{\n  "ts": "2026-07-16T09:00:00+00:00",\n  "commit": "bbbb2222",\n'
    '  "run_id": "self-audit:2",\n  "items": ["R1"],\n'
    '  "summary": "0.91.0 \\u2014 the bug report is fixed"\n}\n'
)

BUG = {"id": "R1", "ts": "2026-07-14T08:00:00+00:00", "routine": "uir",
       "run_id": "uir:20260714-070000", "title": "A util blew up under the sandbox",
       "detail": "exit 2 creating its output dir"}


def _seed(ui, make_routine, *, report=True):
    # a REAL self-audit routine: the page's generic message endpoints (create / edit /
    # withdraw, D74) resolve the slug through the registry, which needs routine.yaml
    make_routine(slug="self-audit")
    audit = ui.routines / "self-audit" / "audit"
    audit.mkdir(parents=True, exist_ok=True)
    if report:
        seed_report(ui.routines, REPORT)
    (audit / "changelog.jsonl").write_text(CHANGELOG, encoding="utf-8")
    seed_reports(ui.routines, [BUG])


def test_messages_page_lists_every_type_with_status_and_history(ui, ui_page, make_routine):
    """All three item types land on one page: the report's finding and decision, the bug
    report from the .control stream, and the archive-only item that survives solely through
    the changelog. Each card shows a status; an archive-only card says so instead of
    inventing prose, and a prose-matched changelog link is labelled best-effort."""
    _seed(ui, make_routine)
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("h1:has-text('Messages')")

    # the report header rides along (window + since-commit), the arrays are items now
    expect(ui_page.locator(".sub")).to_contain_text("findings, decisions and reports")
    expect(ui_page.locator("#ref-F1")).to_contain_text("The thing is broken")
    expect(ui_page.locator("#ref-F1")).to_contain_text("unknown")   # no status on disk yet
    expect(ui_page.locator("#ref-D1")).to_contain_text("Pick a path")
    expect(ui_page.locator("#ref-D1")).to_contain_text("open")
    expect(ui_page.locator("#ref-R1")).to_contain_text("A util blew up")
    expect(ui_page.locator("#ref-R1")).to_contain_text("report")
    expect(ui_page.locator("#ref-R1")).to_contain_text("addressed")  # explicit items: link

    # the archive-only item (F7 lives only in the changelog) carries no prose of its own
    expect(ui_page.locator("#ref-F7")).to_contain_text("archive")
    expect(ui_page.locator("#ref-F7")).to_contain_text("addressed")

    # an item's own history: R1's explicit link vs F7's prose match, labelled
    ui_page.locator("#ref-R1 details summary").click()
    expect(ui_page.locator("#ref-R1")).to_contain_text("linked")
    ui_page.locator("#ref-F7 details summary").click()
    expect(ui_page.locator("#ref-F7")).to_contain_text("best-effort")


def test_messages_filters_narrow_the_list_and_counts_stay_whole(ui, ui_page, make_routine):
    """Type / status / search filters run server-side; the chip counts stay over the
    UNFILTERED set so a chip never counts only what the current filter already shows."""
    _seed(ui, make_routine)
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("#ref-F1")

    ui_page.locator(".filterbar .tag", has_text="reports").click()
    expect(ui_page.locator("#ref-R1")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_have_count(0)
    expect(ui_page.locator(".filterbar .tag", has_text="findings")).to_contain_text("2")
    expect(ui_page).to_have_url(re.compile(r"type=report"))

    ui_page.locator(".filterbar .btn", has_text="clear").click()
    expect(ui_page.locator("#ref-F1")).to_be_visible()

    # search reaches the prose; an archive-only item is findable through its changelog summary
    ui_page.locator(".filterbar input[type=search]").fill("older thing")
    expect(ui_page.locator("#ref-F7")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_have_count(0)


#: A REPLY between routines: it exists because R1 did, and it asks nothing new. Measured on the
#: live ledger 2026-12-23, 1,716 of 3,837 served report rows were rows of this shape.
REPLY = {"id": "R2", "ts": "2026-07-17T08:00:00+00:00", "routine": "scheduler-builder",
         "run_id": "scheduler-builder:20260717-070000", "target": "uir",
         "title": "The util is fixed and shipped", "detail": "Shipped as 0.1.0.",
         "answers": "R1", "closes": True}


def test_the_purpose_chips_separate_raised_issues_from_talk_between_routines(
        ui, ui_page, make_routine):
    """The operator's ask, 2026-12-23: *"we need to separate internal issues from intra routine
    communication"*. `type` says what a row IS, so the `reports` chip spanned both a problem
    somebody raised and the reply saying it was dealt with. These two chips are that split, and
    the guard is that clicking one yields exactly the rows the server counted for it.
    """
    _seed(ui, make_routine)
    seed_reports(ui.routines, [BUG, REPLY])
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("#ref-F1")

    # both populations are there under the one `reports` type chip, which is the conflation
    expect(ui_page.locator(".filterbar .tag", has_text="reports")).to_contain_text("2")

    issues = ui_page.locator(".filterbar .tag", has_text="issues")
    exchange = ui_page.locator(".filterbar .tag", has_text="exchange")
    # the reply is the only exchange row; F1, D1, F7 and R1 are all things somebody raised
    expect(exchange).to_contain_text("1")

    exchange.click()
    expect(ui_page).to_have_url(re.compile(r"purpose=exchange"))
    expect(ui_page.locator("#ref-R2")).to_be_visible()
    expect(ui_page.locator("#ref-R1")).to_have_count(0)
    expect(ui_page.locator("#ref-F1")).to_have_count(0)

    issues.click()
    expect(ui_page).to_have_url(re.compile(r"purpose=issue"))
    expect(ui_page.locator("#ref-R1")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_be_visible()
    expect(ui_page.locator("#ref-R2")).to_have_count(0)

    # and the axis clears with everything else
    ui_page.locator(".filterbar .btn", has_text="clear").click()
    expect(ui_page.locator("#ref-R2")).to_be_visible()
    expect(ui_page.locator("#ref-F1")).to_be_visible()


def test_the_active_chip_separates_the_worklist_from_the_unread_feed(ui, ui_page, make_routine):
    """`open`+`in_progress` spans two different things: maintenance items someone must act on,
    and unread run summaries that come back every time any routine finishes. Summed into one
    number it can never fall to zero by working the backlog, so a steady worklist reads as a
    growing one — which is how "53 open, why does it only ever grow" started (2026-09-15: 37
    items and 16 unread). The chip names both halves.
    """
    _seed(ui, make_routine)
    ui.seed_run("self-audit", "20260915-120000", "finished", summary="what this run did")
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("#ref-F1")

    chip = ui_page.locator(".filterbar .tag", has_text="active")
    # one unread summary beside the seeded worklist — named apart, not summed
    expect(chip).to_contain_text("unread 1")
    expect(chip).not_to_contain_text("active 0")


def test_messages_composer_queues_edits_and_withdraws_feedback(ui, ui_page, make_routine):
    """The reviewer-feedback loop: a comment on a finding lands in the self-audit inbox as
    a tagged message, shows up in "waiting for the next run", stays editable in place (same
    message file, structured audit channel), and withdraws through the generic messages
    endpoint (D74)."""
    _seed(ui, make_routine)
    inbox = ui.routines / "self-audit" / "inbox"
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("#ref-F1")

    ui_page.locator("#ref-F1 textarea").fill("please fix this first")
    ui_page.locator("#ref-F1 button", has_text="send comment").click()

    pending = ui_page.locator(".pending-item", has_text="please fix this first")
    expect(pending).to_be_visible()
    msgs = list(inbox.glob("msg-*.json"))
    assert len(msgs) == 1
    assert json.loads(msgs[0].read_text())["text"] == \
        "[AUDIT feedback · finding F1] please fix this first"

    # the queued comment rides back into the finding's own box, editable in place
    expect(ui_page.locator("#ref-F1 textarea")).to_have_value("please fix this first")
    ui_page.locator("#ref-F1 textarea").fill("actually, do this instead")
    ui_page.locator("#ref-F1 button", has_text="update comment").click()
    expect(ui_page.locator(".pending-item", has_text="actually, do this instead")).to_be_visible()
    assert len(list(inbox.glob("msg-*.json"))) == 1        # SAME file, not a second message

    ui_page.locator("#ref-F1 button", has_text="withdraw").click()
    expect(ui_page.locator(".pending-item")).to_have_count(0)
    assert list(inbox.glob("msg-*.json")) == []


def test_a_queued_messages_attachment_is_shown_back_on_this_page(ui, ui_page, make_routine):
    """D275's second half, on the GLOBAL page. The operator's scope answer was "page too:
    also serve it back for viewing/downloading on the Messages page", and this page lists
    the whole inbox queue — so a file he attached has to be visible HERE, not only on the
    routine's own panel. `naturalWidth` is the assertion: non-zero only if the browser
    decoded real bytes fetched through the authenticated attachment route, where an
    element-exists check would pass over a thumbnail that never loaded.
    """
    import base64

    _seed(ui, make_routine)
    rdir = ui.routines / "self-audit"
    (rdir / "attachments").mkdir(parents=True, exist_ok=True)
    # a 1×1 PNG, so a decoded width of 1 is proof the bytes arrived
    (rdir / "attachments" / "shot.png").write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="))
    (rdir / "inbox").mkdir(parents=True, exist_ok=True)
    (rdir / "inbox" / "msg-20261108-150000-att.json").write_text(json.dumps(
        {"text": "have a look at this\n\n[attached files] attachments/shot.png",
         "ts": "2026-11-08T15:00:00+00:00", "via": "user", "source": "user",
         "attachments": ["attachments/shot.png"]}), encoding="utf-8")

    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    row = ui_page.locator(".pending-item", has_text="have a look at this")
    expect(row).to_be_visible()
    thumb = row.locator("img.att-thumb")
    expect(thumb).to_have_count(1)
    ui_page.wait_for_function(
        "() => { const i = document.querySelector('.pending-item img.att-thumb');"
        "        return i && i.naturalWidth === 1; }")
    assert thumb.get_attribute("src").startswith("blob:")


def test_messages_note_is_a_plain_inbox_message(ui, ui_page, make_routine):
    """The Messages page's own composer is retired (user order 2026-08-12: it duplicated
    the generic channel) — a plain message is queued from the ROUTINE page's Messages
    section; it still lists on this page's waiting list, editable in place (same file)
    and withdrawable."""
    _seed(ui, make_routine)
    inbox = ui.routines / "self-audit" / "inbox"
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("h1:has-text('Messages')")
    expect(ui_page.locator("h2", has_text="Message the next run")).to_have_count(0)
    ui_page.goto(f"{ui.url}/#/routine/self-audit")
    box = ui_page.locator(".msg-composer textarea")
    box.wait_for()
    box.fill("focus on the daemon logging")
    ui_page.locator("button", has_text="Queue for next run").click()
    expect(ui_page.locator(".msg-item", has_text="focus on the daemon logging")
           ).to_be_visible()
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")

    row = ui_page.locator(".pending-item", has_text="focus on the daemon logging")
    expect(row).to_be_visible()
    msgs = list(inbox.glob("msg-*.json"))
    assert len(msgs) == 1
    assert json.loads(msgs[0].read_text())["text"] == "focus on the daemon logging"

    # a plain queued message is editable right on the waiting list — same file, new text
    row.locator("button", has_text="edit").click()
    edit_box = ui_page.locator(".pending-item textarea")
    expect(edit_box).to_have_value("focus on the daemon logging")
    edit_box.fill("focus on the scheduler instead")
    ui_page.locator(".pending-item button", has_text="save").click()
    expect(ui_page.locator(".pending-item", has_text="focus on the scheduler instead")
           ).to_be_visible()
    msgs = list(inbox.glob("msg-*.json"))
    assert len(msgs) == 1
    assert json.loads(msgs[0].read_text())["text"] == "focus on the scheduler instead"

    ui_page.locator(".pending-item button", has_text="withdraw").click()
    expect(ui_page.locator(".pending-item")).to_have_count(0)
    assert list(inbox.glob("msg-*.json")) == []


def test_messages_without_a_report_still_lists_the_archive(ui, ui_page, make_routine):
    """A routine that never produced a report is not an empty page: the changelog archive and
    the bug stream are items in their own right (the page-level composer is retired —
    user order 2026-08-12)."""
    _seed(ui, make_routine, report=False)
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("h1:has-text('Messages')")
    expect(ui_page.locator("#ref-R1")).to_be_visible()
    expect(ui_page.locator("#ref-F7")).to_be_visible()
    expect(ui_page.locator("h2", has_text="Message the next run")).to_have_count(0)


def test_messages_empty_state_without_the_self_audit_routine(ui, ui_page):
    """No self-audit routine is a note in the header, never the whole page: the routines' own
    summaries are still served, and still listed."""
    ui.seed_run("uir", "20261101-160000", "finished", summary="the digest went out")
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    expect(ui_page.locator(".empty .t", has_text="isn't set up yet")).to_be_visible()
    expect(ui_page.locator('[id="ref-uir:20261101-160000"]')).to_be_visible()


def test_messages_defaults_to_the_summaries(ui, ui_page, make_routine):
    """A bare #/messages opens on what the routines told you (operator order 2026-09-05, which
    is what folded the Summary page in here). The maintenance backlog is one chip away — a
    deliberate reversal of D75's "worklist first": the backlog is a producer's view and the
    summaries are the reader's."""
    _seed(ui, make_routine)
    ui.seed_run("uir", "20260905-080000", "finished", summary="the report is published")
    ui_page.goto(f"{ui.url}/#/messages")
    ui_page.wait_for_selector("h1:has-text('Messages')")
    expect(ui_page.locator("#ref-uir\\:20260905-080000")).to_be_visible()
    expect(ui_page.locator("#ref-D1")).to_have_count(0)                # a finding is not shown
    expect(ui_page.locator(".filterbar .tag.on", has_text="summaries")).to_be_visible()
    # the bulk sweep is offered only while summaries are what you are looking at (F303)
    expect(ui_page.get_by_role("button", name="✓ mark all read")).to_be_visible()

    ui_page.locator(".filterbar .tag", has_text="decisions").click()
    expect(ui_page.locator("#ref-D1")).to_be_visible()
    expect(ui_page.get_by_role("button", name="✓ mark all read")).to_have_count(0)


def test_messages_marks_a_summary_read_and_it_stays_read(ui, ui_page, make_routine):
    """`open`/`settled` in the store, "unread"/"read" on the card — the vocabulary is shared
    with the maintenance items, the words on the card are not."""
    _seed(ui, make_routine)
    ui.seed_run("uir", "20260905-080000", "finished", summary="the report is published")
    ui_page.goto(f"{ui.url}/#/messages")
    card = ui_page.locator("#ref-uir\\:20260905-080000")
    expect(card).to_contain_text("unread")

    card.get_by_role("button", name="✓ read").click()
    # settled != open, so the default (open,in_progress) view drops it
    expect(ui_page.locator("#ref-uir\\:20260905-080000")).to_have_count(0)
    store = json.loads((ui.routines / ".control" / "summary-read.json").read_text(encoding="utf-8"))
    assert store["uir"] == "uir:20260905-080000"


def test_messages_defaults_to_the_active_backlog(ui, ui_page, make_routine):
    """Within the maintenance types the worklist default still holds: open + in_progress, with
    the `active` chip lit — the archive (addressed/settled/unknown) needs ?status=all (D75)."""
    _seed(ui, make_routine)
    ui_page.goto(f"{ui.url}/#/messages?type=all")
    ui_page.wait_for_selector("h1:has-text('Messages')")
    expect(ui_page.locator("#ref-D1")).to_be_visible()   # open → shown
    expect(ui_page.locator("#ref-R1")).to_have_count(0)                # addressed → hidden
    expect(ui_page.locator("#ref-F1")).to_have_count(0)                # unknown → hidden
    expect(ui_page.locator(".filterbar .tag.on", has_text="active")).to_be_visible()
    # clearing the filters is the explicit "show everything" and survives as ?status=all
    ui_page.locator(".filterbar .btn", has_text="clear").click()
    expect(ui_page.locator("#ref-R1")).to_be_visible()
    expect(ui_page).to_have_url(re.compile(r"status=all"))


def test_a_settling_reply_names_the_rows_it_finished_on_its_card(ui, ui_page, make_routine):
    """D134 on the surface: a reply that disposes of SEVERAL rows says which ones, and the rows
    it settled read `settled` with it as their `answered_by`.
    """
    make_routine(slug="self-audit")
    rows = [
        {"id": "R1", "ts": "2026-09-10T08:00:00+00:00", "routine": "self-audit",
         "run_id": "self-audit:1", "target": "steward-hub-maintainer", "title": "first thing"},
        {"id": "R2", "ts": "2026-09-10T08:01:00+00:00", "routine": "self-audit",
         "run_id": "self-audit:1", "target": "steward-hub-maintainer", "title": "second thing"},
        {"id": "R3", "ts": "2026-09-11T08:00:00+00:00", "routine": "steward-hub-maintainer",
         "run_id": "shm:1", "target": "self-audit", "title": "both of those are done",
         "answers": "R1", "settles": ["R2"], "closes": True},
    ]
    seed_reports(ui.routines, rows)

    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("h1:has-text('Messages')")

    # the reply NAMES the row it settled beyond the one it answers — each id with its subject,
    # which its link takes on once the one titles read lands (components/reflinks.js)
    expect(ui_page.locator("#ref-R3")).to_contain_text("answers R1 — first thing — closes it")
    expect(ui_page.locator("#ref-R3")).to_contain_text("settles R2 — second thing")
    # and BOTH disposed rows read settled, each pointing back at the reply that did it
    expect(ui_page.locator("#ref-R1")).to_contain_text("settled")
    expect(ui_page.locator("#ref-R2")).to_contain_text("settled")
    expect(ui_page.locator("#ref-R2")).to_contain_text("answered by R3 — both of those are done")
