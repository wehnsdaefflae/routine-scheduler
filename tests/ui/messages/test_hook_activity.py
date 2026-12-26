"""The Messages page's hook activity panel: the one-shots still armed, who spoke into which run in the
last day, and every row of the hook stream under the recipient it belongs to."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from rsched.hooks import mirror
from rsched.messages.reports import ledger
from rsched.scheduling import scheduleproj

PANEL = ".hookact-panel"


def _arm(ui, hook_id, *, slug="uir", hours=2.0, reason="re-check the seat",
         requested_by="ui") -> None:
    fire = datetime.now(UTC) + timedelta(hours=hours)
    scheduleproj.record_armed(ui.routines, {"id": hook_id, "fire_at": fire.isoformat(),
                                            "reason": reason, "requested_by": requested_by,
                                            "created": datetime.now(UTC).isoformat()}, slug)


def _end(ui, hook_id, event) -> None:
    scheduleproj.record_event(ui.routines, hook_id=hook_id, event=event)


def _inject(ui, *, via, text, run_id="uir:20260715-100000", turn=3) -> None:
    mirror.record_injection(ui.routines, run_id=run_id, turn=turn, via=via, text=text,
                            routine="uir")


def _runtree(ui, *, delivered, title, addressee="parent", turn=5,
             run_id="uir:20260715-100000") -> None:
    mirror.record_runtree(ui.routines, hook_id=f"rt-{turn}", routine="uir", run_id=run_id,
                          turn=turn, addressee=addressee, title=title, delivered=delivered)


def test_the_panel_lists_what_fires_next_and_who_spoke_into_which_run(ui, ui_page):
    """A one-shot whose instant has passed is shown as overdue and never dropped, one that fired is
    gone, a channel is named in words, a hand-back that failed to write reads as undelivered, and
    each row links its run."""
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    _arm(ui, "so-live", hours=2, reason="re-check the seat", requested_by="ui")
    _arm(ui, "so-fired", hours=-6, reason="the one that already went")
    _end(ui, "so-fired", "fired")
    _arm(ui, "so-late", hours=-1, reason="the daemon has not taken this yet")
    _inject(ui, via="web-converse", text="stop and read the gate")
    _runtree(ui, delivered=False, title="the fold is red")

    ui_page.goto(f"{ui.url}/#/messages")

    panel = ui_page.locator(PANEL)
    expect(panel).to_be_visible()

    # an ending is a later row about the same id: raw rows would list the fired one as overdue
    fires = panel.locator(".hookact-fire")
    expect(fires).to_have_count(2)
    expect(panel).to_contain_text("re-check the seat")
    expect(panel).to_contain_text("armed by ui")
    expect(panel).not_to_contain_text("the one that already went")
    expect(panel.locator(".hookact-overdue")).to_have_count(1)
    expect(panel).to_contain_text("the daemon has not taken this yet")

    deliveries = panel.locator(".hookact-delivery")
    expect(deliveries).to_have_count(2)
    expect(panel).to_contain_text("you, from the run view's converse box")
    expect(panel).to_contain_text("stop and read the gate")
    expect(panel).to_contain_text("the fold is red")
    expect(panel.locator(".hookact-undelivered")).to_contain_text(
        "not delivered — the write failed")

    link = panel.locator('a[href="#/run/uir:20260715-100000"]').first
    link.click()
    expect(ui_page).to_have_url(f"{ui.url}/#/run/uir:20260715-100000")


def test_a_quiet_instance_says_that_nothing_is_armed_and_nobody_spoke(ui, ui_page):
    """A panel that is missing and one with nothing to report look the same, and only the second
    reassures."""
    ui_page.goto(f"{ui.url}/#/messages")

    panel = ui_page.locator(PANEL)
    expect(panel).to_contain_text("nothing armed")
    expect(panel).to_contain_text("nobody spoke")
    expect(panel.locator(".hookact-fire")).to_have_count(0)
    expect(panel).to_contain_text("the stream is empty")


def test_every_row_of_the_stream_is_attributed_to_a_recipient(ui, ui_page):
    """The three kinds seeded beside the injection stand in neither of the two lists above: a
    report addressed to nobody, a reminder a run left itself, and a hand-back."""
    _inject(ui, via="web-converse", text="stop and read the gate")
    _runtree(ui, delivered=True, title="the fold is green")
    mirror.record_reminder(ui.routines, record={"id": "rem-1", "regex": "^shell: rm ",
                                                "description": "that deletes the tree",
                                                "kind": "action", "scope": "local"},
                           routine="uir", run_id="uir:20260715-100000")
    ledger.filed(ui.routines, report_id="R90", routine="uir",
                 run_id="uir:20260715-100000", title="nobody owns this yet", detail="d")

    ui_page.goto(f"{ui.url}/#/messages")

    panel = ui_page.locator(PANEL)
    expect(panel).to_be_visible()
    rows = panel.locator(".hookact-stream")
    # the routine whose run made three of the rows, and the triage queue of the unaddressed report
    expect(rows).to_have_count(2)
    expect(panel.locator(".hookact-coverage")).to_contain_text("4 rows, all attributed")
    expect(panel.locator(".hookact-queue")).to_contain_text("triage")
    uir = rows.filter(has_text="uir")
    expect(uir).to_contain_text("reminder 1")
    expect(uir).to_contain_text("injection 1")
    expect(uir).to_contain_text("runtree 1")
    panel.locator('a[href="#/routine/uir"]').first.click()
    expect(ui_page).to_have_url(f"{ui.url}/#/routine/uir")


def test_the_recipients_stand_in_bands_and_the_dead_ones_are_folded(ui, ui_page):
    """What waits for a person, the routines that run, and recipients the instance no longer holds:
    the last is the longest and the least to act on, so it is folded, and its rows link nowhere."""
    _inject(ui, via="web-converse", text="stop and read the gate")
    # a recipient the instance does not hold
    mirror.record_injection(ui.routines, run_id="c-20260101-000000:20260101-000000", turn=2,
                            via="web", text="an old conversation", routine="c-20260101-000000")
    ledger.filed(ui.routines, report_id="R90", routine="uir",
                 run_id="uir:20260715-100000", title="nobody owns this yet", detail="d")

    ui_page.goto(f"{ui.url}/#/messages")

    panel = ui_page.locator(PANEL)
    expect(panel.locator(".hookact-band")).to_have_count(3)
    expect(panel.locator('[data-band="queue"]')).to_contain_text("Waiting for you")
    expect(panel.locator('[data-band="live"]')).to_contain_text("The routines you run")
    gone = panel.locator('[data-band="gone"]')
    expect(gone).to_contain_text("Recipients that are gone")

    expect(panel.locator('[data-band="queue"] .hookact-stream')).to_be_visible()
    expect(gone.locator(".hookact-stream")).not_to_be_visible()
    gone.locator("summary").click()
    expect(gone.locator(".hookact-stream")).to_be_visible()
    expect(gone).to_contain_text("c-20260101-000000")

    # its routine page would be a 404
    expect(gone.locator('a[href="#/routine/c-20260101-000000"]')).to_have_count(0)
    expect(gone.locator(".hookact-goneto")).to_contain_text("c-20260101-000000")
    expect(panel.locator('[data-band="live"] a[href="#/routine/uir"]')).to_have_count(1)
