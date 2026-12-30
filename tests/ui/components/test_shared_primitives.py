"""The console's shared primitives (`static/lib/`, `static/components/ui/`), each run in the
browser's ESM context on its own contract, before any page's use of it."""

from __future__ import annotations


def _evaluate(ui, page, script: str):
    page.goto(ui.url)
    page.wait_for_selector(".topbar")
    return page.evaluate(script)


def test_the_count_share_and_stamp_formatters(ui, ui_page):
    """What is not known is a dash and never nought, and a stamp reads by the server's clock."""
    out = _evaluate(ui, ui_page, """() => import('/static/lib/format.js').then((m) => ({
        plural: [m.plural(0, 'run'), m.plural(1, 'run'), m.plural(2, 'run'),
                 m.plural(1, 'body', 'bodies'), m.plural(3, 'body', 'bodies')],
        pct: [m.fmtPct(null), m.fmtPct(undefined), m.fmtPct(0), m.fmtPct(0.126), m.fmtPct('0.5')],
        stamp: [m.fmtStamp('2026-07-08T22:14:59+02:00'), m.fmtStamp(''), m.fmtStamp(null)],
        day: [m.fmtWeekdayTime(new Date(2026, 6, 8, 22, 14)),
              m.fmtWeekdayTime(+new Date(2026, 6, 8, 22, 14)),
              new Intl.DateTimeFormat(undefined, { weekday: 'short', hour: '2-digit',
                minute: '2-digit' }).format(new Date(2026, 6, 8, 22, 14))],
        waits: [m.waitPhrase(1), m.waitPhrase(3)] }))""")
    assert out["plural"] == ["0 runs", "1 run", "2 runs", "1 body", "3 bodies"]
    assert out["pct"] == ["—", "—", "0%", "13%", "50%"]
    assert out["stamp"] == ["2026-07-08 22:14", "—", "—"]
    assert len(set(out["day"])) == 1
    assert out["waits"] == ["1 waits on you", "3 wait on you"]


def test_the_usage_line_and_the_duration(ui, ui_page):
    """One line for what a turn cost, which leaves out what there is none of, with counts and money
    written as everywhere else. A duration drops what does not make a whole unit, so it never shows
    a minute of sixty seconds."""
    out = _evaluate(ui, ui_page, """() => import('/static/lib/format.js').then((m) => {
        const usage = { in: 2300000, out: 1500, cached_in: 12000, cost: 0.05 };
        return { line: m.fmtTokens(usage), count: m.fmtNum(usage.in), cost: m.fmtCost(usage),
                 small: m.fmtTokens({ in: 999, out: 0 }), none: m.fmtTokens(null),
                 durations: [59.6, 119.6, 7170, 3599.9, 0, 3661].map(m.fmtDur) };
    })""")
    assert out == {
        "line": "2.30M in (+12.0k cached) / 1.5k out · $0.0500", "count": "2.30M",
        "cost": "$0.0500", "small": "999 in / 0 out", "none": "",
        "durations": ["59s", "1m 59s", "1h 59m", "59m 59s", "0s", "1h 1m"]}


def test_only_the_newest_read_may_paint(ui, ui_page):
    """The answer of an older read arrives after the newer one's, and one can arrive after its view
    is gone; neither may draw."""
    out = _evaluate(ui, ui_page, """() => import('/static/lib/latest.js').then((m) => {
        const reads = m.newestRead();
        const first = reads.begin();
        const alone = first();
        const second = reads.begin();
        const overtaken = [first(), second()];
        reads.dispose();
        return { alone, overtaken, disposed: [second(), reads.begin()()] };
    })""")
    assert out == {"alone": True, "overtaken": [False, True], "disposed": [False, False]}


_POLLER = """async (scenario) => {
    const { pollWhileLive } = await import('/static/lib/poll.js');
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const node = document.body.appendChild(document.createElement('div'));
    let live = scenario !== 'ended', reads = 0;
    const seen = {};
    const poll = pollWhileLive(node, async (mounted) => {
        reads += 1;
        seen.mounted = mounted();
        if (reads === 2) throw new Error('a read that fails');
    }, { isLive: () => live, everyMs: 40, lastMs: 40,
         ...(scenario === 'no last read' ? { wantsLast: () => false } : {}) });
    seen.atOnce = reads;
    await wait(300);
    seen.whileLive = reads;
    if (scenario === 'removed') node.remove();
    else if (scenario === 'stopped') poll.stop();
    else live = false;
    seen.atEnd = reads;
    await wait(300);
    seen.after = reads - seen.atEnd;
    await wait(200);
    seen.later = reads - seen.atEnd;
    poll.refresh();
    await wait(20);
    seen.refreshed = reads - seen.atEnd - seen.later;
    return seen;
}"""


def _poll(ui, page, scenario: str) -> dict:
    page.goto(ui.url)
    page.wait_for_selector(".topbar")
    return page.evaluate(_POLLER, scenario)


def test_a_live_poller_reads_on_through_a_failure_and_once_more_after_the_end(ui, ui_page):
    """One failed read is no reason to stop, and what the run's close-out wrote comes after its
    end."""
    out = _poll(ui, ui_page, "live")
    assert out["atOnce"] == 1 and out["whileLive"] >= 3      # the second read failed
    # the read armed while live, then the one that finds what the close-out wrote; then silence
    assert out["after"] == 2 and out["later"] == 2
    assert out["refreshed"] == 1


def test_a_live_poller_without_a_last_read_stops_with_the_run(ui, ui_page):
    """Only the read that was already due still comes."""
    out = _poll(ui, ui_page, "no last read")
    assert out["after"] == 1 and out["later"] == 1           # the one already armed


def test_a_run_that_had_ended_is_read_once(ui, ui_page):
    """Nothing more can come."""
    out = _poll(ui, ui_page, "ended")
    assert out["atOnce"] == 1 and out["whileLive"] == 1 and out["later"] == 0


def test_a_live_poller_ends_with_its_node_and_with_stop(ui, ui_page):
    """Neither leaves a read for a page that is gone, not even one that is asked for."""
    for scenario in ("removed", "stopped"):
        out = _poll(ui, ui_page, scenario)
        assert out["whileLive"] >= 3, scenario
        assert out["later"] == 0 and out["refreshed"] == 0, scenario


def test_a_refresh_overtakes_the_read_in_flight_and_costs_no_last_read(ui, ui_page):
    """The read overtaken may not paint, and the read after the run's end still comes, whether the
    refresh met a read in flight or the wait for that last one."""
    out = _evaluate(ui, ui_page, """async () => {
        const { pollWhileLive } = await import('/static/lib/poll.js');
        const wait = (ms) => new Promise((r) => setTimeout(r, ms));
        const node = document.body.appendChild(document.createElement('div'));
        let live = true;
        const answers = [], painted = [];
        const poll = pollWhileLive(node, async (mayPaint) => {
            const n = answers.length;
            await new Promise((r) => answers.push(r));
            if (mayPaint()) painted.push(n);
        }, { isLive: () => live, everyMs: 60000, lastMs: 200 });
        poll.refresh();
        live = false;
        answers[1](); await wait(20);
        answers[0](); await wait(20);
        const overlapped = [...painted];
        poll.refresh();
        answers[2](); await wait(400);
        answers[3]?.(); await wait(400);
        return { overlapped, painted, reads: answers.length };
    }""")
    assert out == {"overlapped": [1], "painted": [1, 2, 3], "reads": 4}


def test_waiting_for_another_party_ends_done_late_or_gone(ui, ui_page):
    """The caller is told which: what it waited for came, its time was up, or its page went. A
    failing step is the caller's to handle."""
    out = _evaluate(ui, ui_page, """async () => {
        const { pollUntil } = await import('/static/lib/poll.js');
        const node = document.body.appendChild(document.createElement('div'));
        const run = async (step, opts) => {
            let steps = 0;
            const how = await pollUntil(node, () => { steps += 1; return step(steps); },
                { everyMs: 20, forMs: 5000, ...opts });
            return [how, steps];
        };
        const done = await run((n) => n === 3);
        const immediate = await run(() => true, { immediate: true, everyMs: 60000 });
        const [late] = await run(() => false, { forMs: 100 });
        const failed = await run(() => { throw new Error('refused'); }).catch((e) => e.message);
        const gone = await run((n) => { if (n === 2) node.remove(); return false; });
        return { done, immediate, late, failed, gone };
    }""")
    assert out == {"done": ["done", 3], "immediate": ["done", 1], "late": "timeout",
                   "failed": "refused", "gone": ["gone", 2]}


def test_a_column_heading_carries_only_what_it_was_given(ui, ui_page):
    """No empty tooltip and no empty class."""
    out = _evaluate(ui, ui_page, """() => import('/static/components/ui/table.js').then((m) => [
        m.th('runs').outerHTML, m.th('cost', 'per run', 'num').outerHTML])""")
    assert out == ["<th>runs</th>", '<th title="per run" class="num">cost</th>']


def test_the_effort_picker_keeps_a_level_the_server_no_longer_lists(ui, ui_page):
    """The stored value is shown and marked. Dropped, it would read as the default, and the next
    save would make that true."""
    out = _evaluate(ui, ui_page, """() => import('/static/components/ui/model-picker.js').then((m) => {
        const read = (sel) => ({ value: sel.value, words: [...sel.options].map((o) => o.text) });
        const attributed = m.effortSelect(['low'], 'low',
            { blank: 'effort: keep', 'aria-label': 'main effort' });
        const late = m.effortSelect();
        late.append(...m.effortOptions(['low']));
        return { unset: read(m.effortSelect(['low', 'high'])), late: read(late),
                 attributed: { ...read(attributed), label: attributed.getAttribute('aria-label'),
                               blank: attributed.hasAttribute('blank') },
                 retired: read(m.effortSelect(['low'], 'max')) };
    })""")
    assert out["unset"] == {"value": "", "words": ["provider default", "low", "high"]}
    assert out["late"] == {"value": "", "words": ["provider default", "low"]}
    assert out["attributed"] == {"value": "low", "words": ["effort: keep", "low"],
                                 "label": "main effort", "blank": False}
    assert out["retired"] == {"value": "max", "words": ["provider default", "low", "max (unknown)"]}


def test_a_model_the_harness_cannot_run_is_offered_disabled(ui, ui_page):
    """It stays in the list, so that a person sees why it is not to be had."""
    out = _evaluate(ui, ui_page, """() => import('/static/components/ui/model-picker.js').then((m) =>
        [m.modelOption('a'), m.modelOption('b', { context_tokens: 8000, fit: 'tight' }),
         m.modelOption('c', { context_tokens: 4000, fit: 'impossible' }, { selected: true })]
          .map((o) => [o.text, o.value, o.disabled, o.selected && o.hasAttribute('selected')]))""")
    assert out == [["a", "a", False, False], ["b · 8.0k ctx · tight window", "b", False, False],
                   ["c · 4.0k ctx", "c", True, True]]


def test_a_long_body_is_clamped_with_a_button_that_opens_it(ui, ui_page):
    """Long by its characters or by its lines; a short one has no button."""
    out = _evaluate(ui, ui_page, """() => import('/static/components/ui/clamped-body.js').then((m) => {
        const long = m.clampedBody('x'.repeat(181), 'msg-text');
        const seen = [[long.node.className, long.toggle.textContent]];
        for (let i = 0; i < 2; i += 1) {
            long.toggle.click();
            seen.push([long.node.className, long.toggle.textContent]);
        }
        return { seen, short: m.clampedBody('x'.repeat(180)).toggle,
                 lines: m.clampedBody('a\\nb').toggle !== null };
    })""")
    assert out["seen"] == [["msg-text clamped", "expand"], ["msg-text", "collapse"],
                           ["msg-text clamped", "expand"]]
    assert out["short"] is None and out["lines"] is True


def test_an_image_token_renders_a_picture_and_a_run_file_waits_for_its_host(ui, ui_page):
    """A remote picture carries its own address. A file of the RUN's gets NO `src` — the route
    serving it is authed and an `<img src>` sends no Authorization header — so the path rides
    `data-src` for the host that mounts it, and prose nobody mounts shows alt text instead of
    broken pictures. Anything that is neither stays the literal text it was written as."""
    out = _evaluate(ui, ui_page, """() => import('/static/lib/md.js').then((m) => {
        const one = (t) => { const n = m.md(t); const img = n.querySelector('img');
            return img ? [img.getAttribute('src'), img.getAttribute('data-src'),
                          img.getAttribute('alt')] : n.textContent; };
        return ['![a shot](https://x.y/s.png)', '![a crop](artifacts/crop.png)',
                '![](attachments/20261230-1-c.png)', '![x](javascript:alert(1))',
                '![x](/etc/passwd)', '![x](../../etc/passwd)',
                '![x](data:image/png;base64,AAA)'].map(one);
    })""")
    assert out[0] == ["https://x.y/s.png", None, "a shot"]
    assert out[1] == [None, "artifacts/crop.png", "a crop"]
    # no alt text given: the path itself labels the picture, never an empty alt
    assert out[2] == [None, "attachments/20261230-1-c.png", "attachments/20261230-1-c.png"]
    # a scheme we will not point an image at, an absolute path and a traversal stay WORDS
    assert out[3:] == ["![x](javascript:alert(1))", "![x](/etc/passwd)",
                       "![x](../../etc/passwd)", "![x](data:image/png;base64,AAA)"]


def test_an_image_source_is_escaped_and_no_later_transform_reaches_into_it(ui, ui_page):
    """md.js is the console's one innerHTML pathway: the text is escaped FIRST and only its own
    transforms may introduce markup. An image's address must therefore never be linkified by the
    bare-URL rule (which would nest an <a> in the attribute) nor carry a quote out of it."""
    out = _evaluate(ui, ui_page, """() => import('/static/lib/md.js').then((m) => {
        const n = m.md('![a](https://x.y/s.png) and ![b](https://x.y/"onerror="alert(1).png)');
        return { imgs: [...n.querySelectorAll('img')].map((i) => i.getAttribute('src')),
                 anchors: n.querySelectorAll('a').length,
                 onerror: [...n.querySelectorAll('*')].some((e) => e.hasAttribute('onerror')),
                 html: n.innerHTML };
    })""")
    assert out["anchors"] == 0, "the bare-URL rule reached inside an image's src"
    assert out["onerror"] is False
    assert "&quot;" in out["html"]          # the quote was escaped, not closed
    assert out["imgs"][0] == "https://x.y/s.png"


def test_a_bare_link_keeps_the_paren_it_opened(ui, ui_page):
    """A paren the URL opened belongs to it with the punctuation before it; the sentence's own
    closing punctuation stays outside."""
    out = _evaluate(ui, ui_page, """() => import('/static/lib/md.js').then((m) =>
        ['see https://x.y/(a.) ok', 'https://x.y/A_(b)', '(https://x.y/z).', 'https://x.y/z, so',
         'see https://x.y/A_(b).', '(see https://x.y/A_(b)).']
          .map((t) => { const n = m.mdInline(t);
                        return [n.querySelector('a').textContent, n.textContent === t]; }))""")
    assert out == [["https://x.y/(a.)", True], ["https://x.y/A_(b)", True],
                   ["https://x.y/z", True], ["https://x.y/z", True],
                   ["https://x.y/A_(b)", True], ["https://x.y/A_(b)", True]]
