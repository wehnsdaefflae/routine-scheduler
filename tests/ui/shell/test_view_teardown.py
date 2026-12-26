"""A page that was left is over: no poll, timer or late answer of its own asks the daemon for
anything, moves the reader or paints. Leaving is an in-page navigation, so nothing but the page's
own teardown ends them."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from ui_helpers import (
    bus_event,
    confirm_modal,
    elapse,
    held_requests,
    open_rail,
    round_trip,
    start_conversation,
    until,
    visible_toast,
    watch_requests,
)

RUN = "20260714-070000"
API = re.compile("/api/")
TREE = re.compile("/tree")
ROUNDS_MS = 13_000        # three rounds of the slowest poll a page keeps (4 s)
RESTART_MS = 7_000        # three rounds of the restart watch, under one of the daemon lamp's


def _leave(page) -> None:
    """Go to Help: a page with no bus listener and no poll of its own."""
    page.evaluate("location.hash = '#/help'")
    page.wait_for_selector("#view h1")


def _live_run(ui, page) -> None:
    """The page of a running run, its children section open, under the page's own clock."""
    ui.seed_run("uir", RUN, "running")
    page.clock.install()
    page.goto(f"{ui.url}/#/run/uir:{RUN}")
    open_rail(page, "children")
    expect(page.locator(".subruntree")).to_be_visible()


def test_leaving_a_live_run_silences_every_request_about_it(ui, ui_page):
    """The page polls while the run lives, and its tree, files, plan, transcript and events all fall
    silent once it is left."""
    _live_run(ui, ui_page)
    polled = watch_requests(ui_page, TREE)
    elapse(ui_page, ROUNDS_MS)
    assert polled, "the mounted page never polled, so its silence would prove nothing"
    _leave(ui_page)
    after = watch_requests(ui_page, API)
    elapse(ui_page, ROUNDS_MS)
    leaked = [u for u in after if RUN in u]
    assert not leaked, f"requests for a run nobody is looking at: {leaked}"


def test_a_run_that_does_not_exist_is_not_polled(ui, ui_page):
    """An old link to a run that retention removed ends in "Run not found", and the rail that was
    mounted before the answer came stops with it."""
    ui_page.clock.install()
    tree = watch_requests(ui_page, TREE)
    ui_page.goto(f"{ui.url}/#/run/uir:20200101-000000")
    expect(ui_page.locator("#view")).to_contain_text("Run not found")
    elapse(ui_page, ROUNDS_MS)
    assert len(tree) <= 1, f"the missing run's children were polled: {tree}"


def test_a_transcript_page_that_lands_late_does_not_scroll_the_next_page(ui, ui_page):
    """A run's page follows its newest message by scrolling the WINDOW, which by then belongs to
    the page the reader went to."""
    ui.seed_run("uir", RUN, "finished", summary="done")
    with held_requests(ui_page, re.compile(rf"/api/runs/uir:{RUN}/transcript\?offset=0")) as held:
        ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
        until(lambda: held, what="the transcript read", page=ui_page)
        ui_page.evaluate("location.hash = '#/library'")
        expect(ui_page.locator("h2", has_text="Global utils")).to_be_attached()
        ui_page.evaluate("window.scrollTo(0, 0)")
        assert ui_page.evaluate("document.body.scrollHeight > window.innerHeight * 2")
    round_trip(ui_page)
    assert ui_page.evaluate("window.scrollY") == 0, "the page that was left scrolled the Library"


def test_a_page_that_fails_part_way_leaves_no_broken_timer(ui, ui_page):
    """A render that throws says so, and what it had armed by then must not go on calling into the
    half-built page: `ui_page` fails on any uncaught error of the time that passes here."""
    ui.seed_run("uir", RUN, "running")
    ui_page.clock.install()
    # the run rail's grip is the one caller of this query
    ui_page.add_init_script("""(() => {
      const real = window.matchMedia.bind(window);
      window.matchMedia = (q) => {
        if (q === "(min-width: 760px)") throw new Error("injected rail failure");
        return real(q);
      };
    })()""")
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    expect(ui_page.locator("#view")).to_contain_text("view failed to load")
    elapse(ui_page, ROUNDS_MS)


def test_leaving_right_after_a_send_does_not_mount_the_conversation_again(ui, ui_page):
    """A send that wakes ANOTHER run mounts the conversation anew a moment later. Mounted into a
    page that was left, it would arm a live tail and two polls that nothing ever stops."""
    ui_page.clock.install()
    slug, _home = start_conversation(ui, ui_page, "Plan the trip.")
    # not the run the stub runner resumes into, so the send takes the remount path
    ui.seed_run(slug, RUN, "finished", home=ui.conversations, summary="done")
    ui_page.reload()
    expect(ui_page.locator(".conv-composer")).to_be_visible()
    ui_page.locator(".conv-view textarea").last.fill("and book the train")
    ui_page.get_by_role("button", name="send").click()
    expect(ui_page.locator(".msg.user.pending")).to_be_visible()
    _leave(ui_page)
    after = watch_requests(ui_page, API)
    elapse(ui_page, ROUNDS_MS)
    leaked = [u for u in after if slug in u]
    assert not leaked, f"the conversation that was left mounted itself again: {leaked}"


def test_leaving_in_the_middle_of_a_search_leaves_the_next_page_alone(ui, ui_page, make_routine):
    """The Messages search waits for a pause in the typing. Left inside it, the timer would write
    the Messages filters into the next page's address."""
    make_routine(slug="self-audit")
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/messages")
    search = ui_page.locator(".filterbar input[type=search]")
    expect(search).to_be_visible()
    search.fill("thing")
    _leave(ui_page)
    after = watch_requests(ui_page, re.compile("/api/items"))
    elapse(ui_page, ROUNDS_MS)
    assert "search=" not in ui_page.url and "status=" not in ui_page.url, ui_page.url
    assert not after, f"the search ran after its page was left: {after}"


def test_a_late_remount_does_not_rebuild_the_page_you_went_to(ui, ui_page):
    """Resuming a run renders its page anew a moment after the click, and that acts on whatever
    page stands there by then."""
    ui.seed_run("uir", RUN, "failed", summary="died")
    ui_page.route(f"**/api/runs/uir:{RUN}/resume-run",
                  lambda route: route.fulfill(json={"ok": True}))
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/run/uir:{RUN}")
    ui_page.get_by_role("button", name="↻ resume run").click()
    expect(visible_toast(ui_page)).to_contain_text("resuming")
    _leave(ui_page)
    ui_page.evaluate("document.querySelector('#view h1').dataset.mine = '1'")
    elapse(ui_page, ROUNDS_MS)
    expect(ui_page.locator("#view h1[data-mine]")).to_have_count(1)


def test_a_late_delete_does_not_pull_you_back(ui, ui_page):
    """Deleting a settings pattern goes back to the Library once the server has answered, unless the
    reader has gone somewhere else."""
    ui_page.goto(f"{ui.url}/#/library/pattern/watcher")
    row = ui_page.locator('.pat[data-pattern="watcher"]')
    expect(row.locator(".pat-body")).to_be_visible()
    row.locator("[data-delete-pattern]").click()
    with held_requests(ui_page, re.compile("/api/patterns/watcher$")) as held:
        confirm_modal(ui_page, "delete")
        until(lambda: held, what="the DELETE", page=ui_page)
        _leave(ui_page)
    round_trip(ui_page)
    assert "#/help" in ui_page.url, f"the late delete went to {ui_page.url}"
    expect(ui_page.locator("#view h1")).to_have_text("Help")


def test_closing_the_activity_section_stops_its_poll(ui, ui_page):
    """The feed of runs is polled while its section is open, and not for content nobody can see."""
    ui.seed_run("uir", RUN, "running")
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/messages")
    panel = ui_page.locator(".activity-panel")
    feed = watch_requests(ui_page, re.compile("limit=300"))    # only the feed asks for so many
    panel.locator("summary").click()
    expect(panel.locator(".logbar")).to_be_visible()
    until(lambda: feed, what="the feed's first read", page=ui_page)
    panel.locator("summary").click()
    expect(panel).not_to_have_attribute("open", "")
    round_trip(ui_page)
    feed.clear()
    elapse(ui_page, ROUNDS_MS)
    assert not feed, f"the activity feed kept polling while folded: {feed}"


def test_leaving_settings_stops_the_restart_watch(ui, ui_page):
    """The server's settings watch a requested restart every two seconds for minutes, also when the
    page was opened while one was pending. One read may be the daemon lamp's own."""
    def pending(route):
        response = route.fetch()
        route.fulfill(response=response, json={**response.json(), "restart_requested": True})
    ui_page.route("**/api/status", pending)
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/settings?section=server")
    expect(ui_page.locator("#view")).to_contain_text("restart is already requested")
    _leave(ui_page)
    polls = watch_requests(ui_page, re.compile("/api/status$"))
    for _ in range(3):            # each round is armed by the answer to the one before
        elapse(ui_page, RESTART_MS // 3)
    assert len(polls) <= 1, f"the restart watch outlived Settings: {len(polls)} reads"


def test_a_pending_refresh_of_the_files_card_dies_with_its_card(ui, ui_page):
    """A burst of file work is folded into one read a moment later, which has no reader once the
    card is gone."""
    ui.seed_run("uir", RUN, "running")
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/help")
    ui_page.wait_for_selector("#view h1")
    files = watch_requests(ui_page, re.compile("/files$"))
    ui_page.evaluate("""async (url) => {
      const { createFileActivity } = await import("/static/components/rail/file-activity.js");
      const box = document.createElement("div");
      document.body.append(box);
      window.__card = { box, files: createFileActivity(box, { url }) };
    }""", f"/api/runs/uir:{RUN}/files")
    expect(ui_page.locator(".filelist")).to_have_count(1)
    until(lambda: files, what="the card's first read", page=ui_page)
    round_trip(ui_page)
    files.clear()
    ui_page.evaluate("() => { window.__card.files.poke(); window.__card.box.remove(); }")
    elapse(ui_page, ROUNDS_MS)
    assert not files, f"the files card read again after it was gone: {files}"


def test_a_tree_stopped_during_its_first_read_stays_stopped(ui, ui_page):
    """The poll is armed by the answer to the read before it, so a stop that lands while the FIRST
    is out has no timer to clear and must still hold."""
    ui_page.clock.install()
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    with held_requests(ui_page, TREE) as held:
        ui_page.evaluate("""(treeUrl) => import('/static/components/rail/subrun-tree.js')
          .then((m) => {
            const host = document.createElement('div');
            document.body.append(host);
            window.__tree = m.createSubRunTree(host, { treeUrl, isLive: () => true });
          })""", f"/api/runs/uir:{RUN}/tree")
        until(lambda: held, what="the first tree read", page=ui_page)
        ui_page.evaluate("window.__tree.stop()")
    after = watch_requests(ui_page, TREE)
    elapse(ui_page, ROUNDS_MS)
    assert not after, f"a stopped tree kept polling: {after}"


def test_leaving_a_development_page_stops_its_read_on_a_finished_run(ui, ui_page):
    """The Changes pages read again a moment after a run finished. The listener goes with the page,
    and so does a read that was already due."""
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/changes/uir")
    ui_page.wait_for_selector(".dev-none, table.chg-table")
    ui_page.wait_for_load_state("networkidle")
    changes = watch_requests(ui_page, re.compile("/api/changes|/health$"))
    bus_event(ui_page, "run_finished", run_id=f"uir:{RUN}", state="finished")
    elapse(ui_page, ROUNDS_MS)
    assert any("/api/changes/uir" in u for u in changes), "the mounted page did not read again"

    bus_event(ui_page, "run_finished", run_id=f"uir:{RUN}", state="finished")
    _leave(ui_page)
    changes.clear()
    bus_event(ui_page, "run_finished", run_id=f"uir:{RUN}", state="finished")
    elapse(ui_page, ROUNDS_MS)
    assert not changes, f"a development page read after it was left: {changes}"
