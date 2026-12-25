"""Action timing is shared by routine transcripts and conversation work folds."""
from playwright.sync_api import expect


def _serve_limits(page, limits):
    """Serve the REAL /api/status with `action_limits` replaced."""
    def patched(route):
        resp = route.fetch()
        body = resp.json()
        body["action_limits"] = limits
        route.fulfill(response=resp, json=body)

    page.route("**/api/status", patched)


def test_the_operation_limit_is_the_served_engine_default_not_a_copy(ui, ui_page):
    """The row compares elapsed time with the limit THE ENGINE would apply, so the engine's
    constants are served (`/api/status.action_limits`, engine/actions/limits.py) and read here.
    """
    _serve_limits(ui_page, {"util": 300, "script": 300, "shell": 300, "wait": 42})
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); box.dataset.limits = '';
      document.body.append(box);
      const t = createTranscript(box, {isLive: () => true});
      t.add({type:'assistant_action', turn:1, ts:new Date().toISOString(),
        payload:{kind:'shell', command:'sleep 1', say:'Served shell limit'}});
      t.add({type:'assistant_action', turn:2, ts:new Date().toISOString(),
        payload:{kind:'wait', all:true, say:'Served wait limit'}});
    }""")
    rows = ui_page.locator("[data-limits] .action-time")
    expect(rows).to_have_count(2)                     # present before anything about them
    expect(rows.nth(0)).to_contain_text("5m 0s operation limit")
    expect(rows.nth(1)).to_contain_text("42s operation limit")
    # the bar is scaled to the served limit too, not only the words
    bar = rows.nth(0).locator("progress")
    expect(bar).to_have_count(1)
    assert bar.evaluate("node => node.max") == 300


def test_the_actions_own_timeout_still_wins_over_the_served_default(ui, ui_page):
    """Two halves of the same contract, in one load. An action that NAMES its `timeout_s` is
    measured against that, not against the served default — the served map answers only for an
    action that named none. And a kind the server does not name has no operation limit at all,
    which the row says instead of inventing one.
    """
    _serve_limits(ui_page, {"shell": 300})
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); box.dataset.own = '';
      document.body.append(box);
      const t = createTranscript(box, {isLive: () => true});
      t.add({type:'assistant_action', turn:1, ts:new Date().toISOString(),
        payload:{kind:'shell', command:'sleep 1', timeout_s:900, say:'Its own timeout'}});
      t.add({type:'assistant_action', turn:2, ts:new Date().toISOString(),
        payload:{kind:'util', name:'slowpoke', say:'A kind the server did not name'}});
    }""")
    rows = ui_page.locator("[data-own] .action-time")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("15m 0s operation limit")
    expect(rows.nth(1)).to_contain_text("no fixed action deadline")


def test_action_time_advances_and_stops_on_observation(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); document.body.append(box);
      window.timingFixture = createTranscript(box, {isLive: () => true});
      window.timingFixture.add({type:'assistant_action', turn:1, ts:new Date().toISOString(),
        payload:{kind:'shell', command:'sleep 5', timeout_s:10, say:'Timing fixture'}});
    }""")
    clock = ui_page.locator(".action-time").last
    expect(clock).to_contain_text("10s operation limit")
    expect(clock).to_have_class("action-time faint small running")
    ui_page.wait_for_function("document.querySelector('.action-time progress').value > 0.5")
    ui_page.evaluate("window.timingFixture.add({type:'observation', turn:1, ts:new Date().toISOString(), payload:{kind:'shell',exit:0}})")
    expect(clock).to_contain_text("completed")
    expect(clock).not_to_have_class("action-time faint small running")


def test_a_running_call_offers_the_cancel_and_sends_its_turn(ui, ui_page):
    """F586 / D160-C, step B4: the operator's own words were *"i want the option to cancel a util
    run. just the once currently running. via a red x or sth on the message."*
    """
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); document.body.append(box);
      window.cancelCalls = [];
      window.cancelFixture = createTranscript(box, {isLive: () => true,
        cancelAction: (turn) => { window.cancelCalls.push(turn); return Promise.resolve({ok:true}); }});
      window.cancelFixture.add({type:'assistant_action', turn:12, ts:new Date().toISOString(),
        payload:{kind:'util', name:'slowpoke', timeout_s:300, say:'Cancel fixture'}});
    }""")
    cancel = ui_page.locator(".action-cancel").last
    expect(cancel).to_be_visible()
    expect(cancel).to_have_attribute("title", "Stop this util call (turn 12). The run itself carries on.")
    cancel.click()
    ui_page.wait_for_function("window.cancelCalls.length === 1")
    assert ui_page.evaluate("window.cancelCalls") == [12]
    # the row says the cancel is on its way, not that the call is already over: the engine polls
    # control.json every quarter second
    expect(ui_page.locator(".action-time").last).to_contain_text("cancel sent for turn 12")
    expect(cancel).to_be_hidden()


def test_the_cancel_is_absent_where_there_is_no_call_to_stop(ui, ui_page):
    """Three cases in one load, because each would be a promise the system cannot keep:
    a replayed (not live) row, a row whose action runs no child process, and a view that was
    given no cancel at all.
    """
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const mk = (opts, payload) => {
        const box = document.createElement('div'); document.body.append(box);
        const t = createTranscript(box, opts);
        t.add({type:'assistant_action', turn:3, ts:new Date().toISOString(), payload});
        return box;
      };
      const cancelAction = () => Promise.resolve({});
      window.notLive = mk({isLive: () => false, cancelAction},
                          {kind:'util', name:'slowpoke', say:'x'});
      window.notAProcess = mk({isLive: () => true, cancelAction},
                              {kind:'read_file', path:'note.md', say:'x'});
      window.noHandler = mk({isLive: () => true}, {kind:'shell', command:'sleep 9', say:'x'});
    }""")
    # ABSENT, not merely hidden. A hidden button is still in the DOM, still in the keyboard
    # focus order, and one `hidden = false` away from offering a cancel for a turn that has
    # long since passed — so the count is the assertion, and this is what caught the first
    # draft of the component building the control for a replayed row and hiding it.
    for box in ("notLive", "notAProcess", "noHandler"):
        count = ui_page.evaluate(f"window.{box}.querySelectorAll('.action-cancel').length")
        assert count == 0, f"{box} offered a cancel there is no running process for"
        visible = ui_page.evaluate(
            f"[...window.{box}.querySelectorAll('.action-cancel')]"
            f".filter((b) => b.offsetParent !== null).length")
        assert visible == 0, f"{box} SHOWS a cancel there is no running process for"


def test_a_failed_cancel_does_not_read_as_a_successful_one(ui, ui_page):
    """The failure that matters: a cancel the server refused (a finished run answers 409) must
    not leave the row looking stopped. The button comes back and the reason is ON the row —
    a silent failure here means the operator watches a call they believe they stopped.
    """
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); document.body.append(box);
      window.failFixture = createTranscript(box, {isLive: () => true,
        cancelAction: () => Promise.reject(new Error('run is not active; nothing to cancel'))});
      window.failFixture.add({type:'assistant_action', turn:5, ts:new Date().toISOString(),
        payload:{kind:'script', name:'helper', say:'Failing cancel fixture'}});
    }""")
    cancel = ui_page.locator(".action-cancel").last
    cancel.click()
    expect(ui_page.locator(".action-time").last).to_contain_text(
        "cancel failed: run is not active; nothing to cancel")
    expect(cancel).to_be_visible()
    expect(cancel).to_be_enabled()


def test_the_cancel_goes_away_when_the_observation_lands(ui, ui_page):
    """However the call ended, the control must not linger: its turn is now in the past, and the
    endpoint keys by turn, so a stale ✕ would be a button that silently does nothing.
    """
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); document.body.append(box);
      window.endFixture = createTranscript(box, {isLive: () => true,
        cancelAction: () => Promise.resolve({})});
      window.endFixture.add({type:'assistant_action', turn:8, ts:new Date().toISOString(),
        payload:{kind:'shell', command:'sleep 1', timeout_s:120, say:'Ending fixture'}});
    }""")
    expect(ui_page.locator(".action-cancel").last).to_be_visible()
    ui_page.evaluate("""window.endFixture.add({type:'observation', turn:8,
      ts:new Date().toISOString(), payload:{kind:'shell', exit:0}})""")
    expect(ui_page.locator(".action-cancel").last).to_be_hidden()


def test_conversation_action_time_has_no_invented_file_deadline(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createChat} = await import('/static/views/conversations/chat.js');
      const box = document.createElement('div'); document.body.append(box);
      const chat = createChat(box, {isLive: () => true});
      chat.add({type:'assistant_action', turn:1, ts:new Date().toISOString(),
        payload:{kind:'read_file', path:'note.md', say:'Read fixture'}});
      document.querySelector('.work-fold').open = true;
    }""")
    expect(ui_page.locator(".action-time").last).to_contain_text("no fixed action deadline")


def test_replayed_action_time_is_static_and_respects_reduced_motion(ui, ui_page):
    """Historical completion uses event timestamps, not time since opening the page."""
    ui_page.emulate_media(reduced_motion="reduce")
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const box = document.createElement('div'); document.body.append(box);
      const transcript = createTranscript(box, {isLive: () => true});
      transcript.add({type:'assistant_action', turn:1, ts:'2026-09-12T00:00:00Z',
        payload:{kind:'util',name:'example',say:'Historical fixture'}});
      transcript.add({type:'observation',turn:1,ts:'2026-09-12T00:00:05Z',
        payload:{kind:'util',exit:0}});
    }""")
    clock = ui_page.locator(".action-time").last
    expect(clock).to_contain_text("completed · 5s elapsed · 5m 0s operation limit")
    expect(clock).not_to_have_class("action-time faint small running")
    assert clock.locator("progress").evaluate("node => node.value") == 5
    assert ui_page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches")


def test_what_became_of_a_cancel_stays_on_the_running_row(ui, ui_page):
    """The clock redraws four times a second. A redraw must not wipe the reason a cancel failed,
    or that one is on its way: nobody reads a line that stands for a quarter second. The call's
    end replaces it."""
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.evaluate("""async () => {
      const {createTranscript} = await import('/static/components/transcript/transcript.js');
      const mk = (id, cancelAction) => {
        const box = document.createElement('div'); box.id = id; document.body.append(box);
        const t = createTranscript(box, {isLive: () => true, cancelAction});
        t.add({type:'assistant_action', turn:7, ts:new Date().toISOString(),
               payload:{kind:'shell', command:'sleep 60', say:'x'}});
        return t;
      };
      window.refused = mk('refused', () => Promise.reject(new Error('run is not active')));
      window.taken = mk('taken', () => Promise.resolve({}));
    }""")
    for box in ("refused", "taken"):
        ui_page.locator(f"#{box} .action-cancel").click()
    ui_page.wait_for_timeout(900)          # past several redraws
    refused, taken = (ui_page.locator(f"#{box} .action-time-label") for box in ("refused", "taken"))
    expect(refused).to_contain_text("cancel failed: run is not active")
    expect(refused).to_contain_text("elapsed")
    expect(taken).to_contain_text("cancel sent for turn 7")

    ui_page.evaluate("""window.taken.add({type:'observation', turn:7,
      ts:new Date().toISOString(), payload:{kind:'shell', exit:125}})""")
    expect(taken).to_contain_text("completed")
    expect(taken).not_to_contain_text("cancel sent")
