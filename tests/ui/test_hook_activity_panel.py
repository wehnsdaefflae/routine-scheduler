"""The Messages page's hook-activity panel on the real console: the one-shots still armed and the
last day's mid-run injections and run-tree hand-backs, each as a ROW the operator can read — the
two questions the hook stream exists to answer for the instance and had no reader for. It sits
where the report ledger is read because that ledger IS the stream's majority, and a test that
loads the Routines page instead would pass while the panel the operator asked for was gone."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from rsched.hooks import mirror
from rsched.messages.reports import reportproj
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

    # FIRES NEXT: the pending fold comes first, so a one-shot that already FIRED is not here —
    # its ending is a later row about the same id, and ordering raw rows would list it as overdue
    fires = panel.locator(".hookact-fire")
    expect(fires).to_have_count(2)
    expect(panel).to_contain_text("re-check the seat")
    expect(panel).to_contain_text("armed by ui")
    expect(panel).not_to_contain_text("the one that already went")
    # a pending one-shot past its instant is shown AS SUCH, never dropped
    expect(panel.locator(".hookact-overdue")).to_have_count(1)
    expect(panel).to_contain_text("the daemon has not taken this yet")

    # SPOKEN INTO RUNS: the channel in words, and a failed run-tree write read as undelivered
    deliveries = panel.locator(".hookact-delivery")
    expect(deliveries).to_have_count(2)
    expect(panel).to_contain_text("you, from the run view's converse box")
    expect(panel).to_contain_text("stop and read the gate")
    expect(panel).to_contain_text("the fold is red")
    expect(panel.locator(".hookact-undelivered")).to_contain_text(
        "not delivered — the write failed")

    # the run a row is about is reachable from the row
    link = panel.locator('a[href="#/run/uir:20260715-100000"]').first
    link.click()
    expect(ui_page).to_have_url(f"{ui.url}/#/run/uir:20260715-100000")


def test_the_routines_page_no_longer_carries_the_panel(ui, ui_page):
    """The move has two halves and only one of them is visible on the page it moved TO."""
    _arm(ui, "so-live", hours=2, reason="re-check the seat", requested_by="ui")
    _inject(ui, via="web-converse", text="stop and read the gate")

    ui_page.goto(f"{ui.url}/#/routines")
    expect(ui_page.locator("table.list, .empty").first).to_be_visible()
    expect(ui_page.locator(PANEL)).to_have_count(0)
    expect(ui_page.locator(".hookact-fire")).to_have_count(0)

    ui_page.goto(f"{ui.url}/#/messages")
    expect(ui_page.locator(PANEL)).to_have_count(1)
    expect(ui_page.locator(PANEL)).to_contain_text("re-check the seat")


def test_a_quiet_instance_renders_both_readings_rather_than_nothing(ui, ui_page):
    """An absent panel and a quiet one are indistinguishable, and only one of them reassures."""
    ui_page.goto(f"{ui.url}/#/messages")

    panel = ui_page.locator(PANEL)
    expect(panel).to_contain_text("nothing armed")
    expect(panel).to_contain_text("nobody spoke")
    expect(panel.locator(".hookact-fire")).to_have_count(0)
    expect(panel).to_contain_text("the stream is empty")


def test_the_panel_reads_the_whole_stream_by_recipient_not_only_the_two_windows(ui, ui_page):
    """The campaign's own claim, on the page: every row of the stream is attributed to somebody
    and the coverage says so. The rows seeded here are exactly the three the two sections above
    cannot show between them — a report nobody was addressed, a reminder a run left ITSELF and a
    run-tree hand-back — because a reading that covered only injections would still pass a test
    that seeded an injection."""
    _inject(ui, via="web-converse", text="stop and read the gate")
    _runtree(ui, delivered=True, title="the fold is green")
    mirror.record_reminder(ui.routines, record={"id": "rem-1", "regex": "^shell: rm ",
                                                "description": "that deletes the tree",
                                                "kind": "action", "scope": "local"},
                           routine="uir", run_id="uir:20260715-100000")
    reportproj.filed(ui.routines, report_id="R90", routine="uir",
                     run_id="uir:20260715-100000", title="nobody owns this yet", detail="d")

    ui_page.goto(f"{ui.url}/#/messages")

    panel = ui_page.locator(PANEL)
    expect(panel).to_be_visible()
    rows = panel.locator(".hookact-stream")
    # two groups: the routine whose run produced three of the rows, and the triage queue the
    # unaddressed report belongs to — the fold must not collapse the second into the first
    expect(rows).to_have_count(2)
    expect(panel.locator(".hookact-coverage")).to_contain_text("4 rows, all attributed")
    expect(panel.locator(".hookact-queue")).to_contain_text("triage")
    # the routine's own group names its sources, and the reminder row is in it — the 566 rows on
    # this instance that no page read before this section existed
    uir = rows.filter(has_text="uir")
    expect(uir).to_contain_text("reminder 1")
    expect(uir).to_contain_text("injection 1")
    expect(uir).to_contain_text("runtree 1")
    # and the recipient is reachable as the routine it is
    panel.locator('a[href="#/routine/uir"]').first.click()
    expect(ui_page).to_have_url(f"{ui.url}/#/routine/uir")


def test_the_stream_list_is_banded_rather_than_one_flat_list(ui, ui_page):
    """The operator, 2026-12-23: the panel was *"super confusing as a simple list"*. Ordered by
    weight alone the fold put the two queues a PERSON drains among recipients the fleet no longer
    holds — 75 rows on the live instance, 41 of them dead. Each band is its own disclosure saying
    what it holds, and the dead one is folded: largest by recipient count, least actionable.
    """
    _inject(ui, via="web-converse", text="stop and read the gate")
    # a run of a routine this instance does NOT have: a finished conversation or a retired
    # routine, whose rows nothing will ever read
    mirror.record_injection(ui.routines, run_id="c-20260101-000000:20260101-000000", turn=2,
                            via="web", text="an old conversation", routine="c-20260101-000000")
    reportproj.filed(ui.routines, report_id="R90", routine="uir",
                     run_id="uir:20260715-100000", title="nobody owns this yet", detail="d")

    ui_page.goto(f"{ui.url}/#/messages")

    panel = ui_page.locator(PANEL)
    expect(panel.locator(".hookact-band")).to_have_count(3)
    expect(panel.locator('[data-band="queue"]')).to_contain_text("Waiting for you")
    expect(panel.locator('[data-band="live"]')).to_contain_text("The routines you run")
    gone = panel.locator('[data-band="gone"]')
    expect(gone).to_contain_text("Recipients that are gone")

    # the two live bands are open and the dead one is FOLDED — its rows are in the DOM, so
    # nothing was dropped, but they are not what the panel opens on
    expect(panel.locator('[data-band="queue"] .hookact-stream')).to_be_visible()
    expect(gone.locator(".hookact-stream")).not_to_be_visible()
    gone.locator("summary").click()
    expect(gone.locator(".hookact-stream")).to_be_visible()
    expect(gone).to_contain_text("c-20260101-000000")

    # a recipient the fleet no longer has gets NO link: its routine page would be a 404
    expect(gone.locator('a[href="#/routine/c-20260101-000000"]')).to_have_count(0)
    expect(gone.locator(".hookact-goneto")).to_contain_text("c-20260101-000000")
    # while a live one is still reachable as the routine it is
    expect(panel.locator('[data-band="live"] a[href="#/routine/uir"]')).to_have_count(1)
