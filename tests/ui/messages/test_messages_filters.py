"""The Messages page's FILTER BAR on the real console (`static/views/messages/filters.js`):
the chips that narrow the list, and the contract that makes a chip honest — the number on it is
the number of rows clicking it yields, counted over the UNFILTERED set. `test_messages_page.py`
covers the page around the bar: the cards and the inbox queue.
"""

import re

from playwright.sync_api import expect

from helpers import seed_reports
from ui_helpers import seed_report

REPORT = {
    "schema": 1, "run_id": "self-audit:20260716-200000",
    "generated": "2026-07-16T20:00:00+00:00",
    "since": {"commit": "abc1234f", "window": "2 runs"},
    "summary": "F1 is carried this run; D1 awaits you.",
    "findings": [{"id": "F1", "severity": "problem", "title": "The thing is broken",
                  "detail": "Blocked on D1.", "evidence": ["src/rsched/engine/loop/loop.py"]}],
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

#: A problem a routine RAISED: somebody still has to act on it.
BUG = {"id": "R1", "ts": "2026-07-14T08:00:00+00:00", "routine": "uir",
       "run_id": "uir:20260714-070000", "title": "A util blew up under the sandbox",
       "detail": "exit 2 creating its output dir"}

#: A REPLY between routines: it exists because R1 did, and it asks nothing new. Measured on the
#: live ledger 2026-12-23, 1,716 of 3,837 served report rows were rows of this shape.
REPLY = {"id": "R2", "ts": "2026-07-17T08:00:00+00:00", "routine": "scheduler-builder",
         "run_id": "scheduler-builder:20260717-070000", "target": "uir",
         "title": "The util is fixed and shipped", "detail": "Shipped as 0.1.0.",
         "answers": "R1", "closes": True}


def _seed(ui, make_routine, *, rows=(BUG,)):
    # a REAL self-audit routine: the page's generic message endpoints resolve the slug through
    # the registry, which needs routine.yaml
    make_routine(slug="self-audit")
    audit = ui.routines / "self-audit" / "audit"
    audit.mkdir(parents=True, exist_ok=True)
    seed_report(ui.routines, REPORT)
    (audit / "changelog.jsonl").write_text(CHANGELOG, encoding="utf-8")
    seed_reports(ui.routines, list(rows))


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


def test_the_purpose_chips_separate_raised_issues_from_talk_between_routines(
        ui, ui_page, make_routine):
    """The operator's ask, 2026-12-23. `type` says what a row IS, so the `reports` chip spanned
    both a problem somebody raised and the reply saying it was dealt with. These two chips are
    that split, and the guard is that clicking one yields exactly the rows counted for it.
    """
    _seed(ui, make_routine, rows=(BUG, REPLY))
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


def test_a_reload_leaves_the_search_box_its_focus(ui, ui_page, make_routine):
    """The search reloads the list while a word is still being typed, and each reload redraws the
    bar around the box: losing the focus there would drop the rest of the word."""
    _seed(ui, make_routine)
    ui_page.goto(f"{ui.url}/#/messages?status=all&type=all")
    ui_page.wait_for_selector("#ref-F1")
    search = ui_page.locator(".filterbar input[type=search]")
    search.press_sequentially("older")
    expect(ui_page.locator("#ref-F1")).to_have_count(0)          # the reload has landed
    expect(ui_page.locator("#ref-F7")).to_be_visible()
    expect(search).to_be_focused()
    ui_page.keyboard.type(" thing")
    expect(search).to_have_value("older thing")
