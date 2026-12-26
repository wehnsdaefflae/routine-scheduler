"""Steps through the console that several browser tests take the same way, and the state on disk
they seed before taking them. Imports playwright, so only the browser suite may."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from playwright.sync_api import expect

from rsched.core.paths import append_jsonl, atomic_write_json
from rsched.fleet import lanes
from rsched.measures import overhead_reading
from rsched.measures.overhead_reading import current_recipe
from rsched.runs.usage_stream import WORKFLOW_USAGE_FILE


def seed_report(routines: Path, report: dict, *, slug: str = "self-audit") -> None:
    """Seed a self-audit report the way a LIVE INSTANCE has one: the file written AND the rows
    observed onto the item stream.

    The served rows AND the report header come from the hook stream, with `audit/report.json` its
    projection, so a fixture that only writes the file seeds a report the page cannot see.
    """
    from rsched.items.records import observe

    audit = Path(routines) / slug / "audit"
    audit.mkdir(parents=True, exist_ok=True)
    atomic_write_json(audit / "report.json", report)
    observe(Path(routines), report)


def unfold(page) -> None:
    """Show the routine page's Settings tab, then open every settings group and each group's
    "more" menu."""
    settings_tab(page)
    page.evaluate("() => { for (const d of document.querySelectorAll("
                  "'details.rgroup, details.rmore')) d.open = true; }")


#: The Routines page's `⋯` menu: its state filter, sort, card view and the lane toolbar.
ROUTINES_MENU = "filters, sort, view and lanes"


def open_menu(page, label: str = ROUTINES_MENU) -> None:
    """Open the page's `⋯` menu named `label` (components/ui/more-menu.js), as a reader does: the
    controls it holds are hidden until then."""
    menu = page.locator(f'details.more-menu:has(> summary[aria-label="{label}"])')
    menu.wait_for(state="attached")
    if not menu.evaluate("e => e.open"):
        menu.locator(":scope > summary").click()


#: The run page's `⋯` menu: rewind and undo, the model switch, follow, and the run's details.
RUN_MENU = "more for this run"


def open_rail(page, *names: str) -> None:
    """Unfold the run rail's sections `names` (components/rail/rail.js) as a reader does: only what
    the run made and its goal arrive open. A section added late is waited for first."""
    for name in names:
        cap = page.locator(f'.rail-cap[data-rail="{name}"]')
        cap.wait_for()
        if "closed" in (cap.get_attribute("class") or "").split():
            cap.click()


def answered_row(page, text: str | None = None):
    """A row of the Decisions page's answered view (`?view=answered`), unfolded: a settled
    decision is a one-line summary (views/decisions/settled-card.js) until the reader opens it."""
    rows = page.locator(".question-item.answered")
    row = rows.filter(has_text=text).first if text else rows.first
    expect(row).to_be_visible()
    if not row.evaluate("e => e.open"):
        row.locator(":scope > summary").click()
    return row


def open_week(page) -> None:
    """Unfold the Routines page's week schedule, as a reader does: it arrives folded."""
    panel = page.locator("details.weekpanel")
    panel.wait_for(state="attached")
    if not panel.evaluate("e => e.open"):
        panel.locator(":scope > summary").click()


def settings_tab(page) -> None:
    """Show the routine page's Settings tab (components/ui/page-tabs.js), as a fix link does."""
    page.wait_for_selector(".rgroup-head", state="attached")
    page.evaluate("() => document.querySelector('[data-tab-pane=\"settings\"]')"
                  "?.dispatchEvent(new CustomEvent('tab-show'))")


def open_playbooks(page) -> None:
    """Open the new-conversation screen's playbook fold, which is CLOSED by default (b18) —
    Playwright will not click a card inside a collapsed `<details>`. Waits for the render
    first: the host stamps the catalog's size whether or not it mounts anything, so this
    cannot open a fold that does not exist yet."""
    page.wait_for_selector("[data-pb-count]")
    page.evaluate("() => { const d = document.querySelector('details.pb-pick');"
                  " if (d) d.open = true; }")


def picker_ready(picker):
    """Wait for a directory picker's OPENING listing to land before typing a path into it;
    returns the picker's listing.

    That listing writes the folder it shows into the path field when the field still holds
    what it held when the listing began (dir-picker.js). A `fill` selects the field, then
    inserts — and a listing landing between the two finds the field unchanged, writes the
    daemon's home, and the typed path is appended to it.
    """
    listing = picker.locator(".dirpicker-list")
    expect(listing.locator(":scope > div:not(.muted)")).to_be_visible()     # its rows, or its error
    return listing


def open_section(ui, page, section: str):
    """The fixture routine's page with `#<section>` — a section that sits in its group's
    "more" — unfolded; returns the section's panel."""
    page.goto(f"{ui.url}/#/routine/uir?tab=settings")
    page.wait_for_selector(f"#{section}", state="attached")
    page.evaluate(f"() => document.getElementById('{section}').closest('details').open = true")
    return page.locator(f"#{section} + .panel")


def visible_toast(page):
    """The console's toast while it shows — where a save, a refusal or a confirm reports."""
    return page.locator("#toast:not([hidden])")


def accept(page) -> None:
    """Click the accept bar's one button: the routine page writes its draft nowhere else."""
    page.locator(".accept-bar [data-accept]").click()


def confirm_modal(page, label: str) -> None:
    """Answer the themed confirm dialog (components/ui/dialog.js) with its button named `label`.
    Native dialogs are gone; one appearing anywhere would block and fail the test, which is
    the point."""
    page.locator(".modal-overlay").get_by_role("button", name=label, exact=True).click()


def stored_config(ui, slug: str = "uir") -> dict:
    """What a routine's routine.yaml says now — where an act that claims to have landed has to
    show up."""
    return yaml.safe_load((ui.routines / slug / "routine.yaml").read_text(encoding="utf-8"))


def configure(ui, slug: str = "uir", **over) -> None:
    """Merge `over` into a routine's routine.yaml, as a hand edit would."""
    path = ui.routines / slug / "routine.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg.update(over)
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")


def seed_overhead(ui, slug: str = "uir", share: float = 0.5, runs: int = 3) -> None:
    """Land `runs` depth-0 usage rows whose measured `process_share` is `share` — the record the
    process-overhead invariant reads (measures/overhead_reading.py). Here, not in the one test
    file that seeds it, because that file is held at its size ceiling.

    The counts are derived from `overhead_reading.MIN_ACTIONS` rather than written out, because the
    reading sets a run aside as too SHORT to be evidence when its three counts sum below that
    floor (`_landed`) — and a set-aside run yields no reading at all, so the surface row this
    seeds simply does not render. Hard-coded counts made the fixture pin whatever the floor
    happened to be: at 5/5/0 they summed to 10, which cleared the floor of 8 and stopped
    clearing it when the floor became 12, redding a browser test that is about surface rows and
    not about overhead at all. Keeping `process_share` the caller's number is what matters here;
    the totals only have to be long enough to be judged.
    """
    recipe = current_recipe(ui.routines / slug)       # only runs of the CURRENT recipe count
    process = max(1, round(overhead_reading.MIN_ACTIONS * share))
    task = max(overhead_reading.MIN_ACTIONS - process, 1)
    for n in range(runs):
        append_jsonl(ui.routines / ".control" / WORKFLOW_USAGE_FILE, {
            "routine": slug, "run_id": f"{slug}:20260901-07000{n}", "depth": 0, "status": "ok",
            "recipe_commit": recipe,
            "quality": {"overhead": {"task": task, "process": process, "friction": 0,
                                     "process_share": share}}})


#: The surface row `seed_gate` produces lands on this check's row in the Run gate section.
GATE_ROW = '[data-gate-check-id="queue"]'


def seed_gate(ui, slug: str = "uir", asks: int = 5) -> None:
    """A gate whose `queue` check answered work on every one of `asks` fires — the record the
    gate's yield reading names (measures/gate_yield.py). Both permission layers are written
    explicitly so no other surface row appears. Here because test_surface_fix.py is held at its
    size ceiling."""
    configure(ui, slug, permissions=[], capabilities={"actions": [], "utils": []},
              run_gate={"enabled": True, "checks": [
                  {"kind": "weekdays", "days": [0], "id": "queue"},
                  {"kind": "max_quiet", "days": 14, "id": "heartbeat"}]})
    for n in range(asks):
        run_dir = ui.seed_run(slug, f"2026090{n}-070000", "finished", summary="done")
        atomic_write_json(run_dir / "gate.json", {
            "decision": "run", "reason": "a Monday", "source": {"kind": "routine"},
            "checks": [{"id": "queue", "kind": "weekdays", "work": True, "reason": "a Monday"}]})


def open_conversation_setup(ui, page) -> None:
    """Open a new conversation's page with its pre-start settings EXPANDED, the way a person who
    wants them does: the panel starts closed, and every control in it lives behind its summary."""
    page.goto(f"{ui.url}/#/conversations")
    setup = page.locator(".conv-setup")
    expect(setup).to_have_count(1)
    if setup.get_attribute("open") is None:
        setup.locator("summary").first.click()
    expect(setup).to_have_attribute("open", "")


def start_conversation(ui, page, text: str) -> tuple[str, Path]:
    """Start a conversation from the composer with `text` as its first message, the way a
    person does (the composer posts and routes). Returns its slug and its directory, once the
    page has moved to it."""
    page.goto(f"{ui.url}/#/conversations")
    page.locator(".conv-new textarea").fill(text)
    page.get_by_role("button", name="start conversation").click()
    page.wait_for_url("**/conversations/**")
    slug = page.url.rsplit("/", 1)[-1]
    return slug, ui.conversations / slug


def lane_members(ui, lane_id: str) -> list[str]:
    """The slugs a lane holds, in fire order, as the lane store has them."""
    rec = lanes.get(ui.routines, lane_id)
    return [m["slug"] for m in (rec["members"] if rec else [])]


def hold_requests(page, pattern, *, method: str | None = None) -> list:
    """Route `pattern` and HOLD every request it matches (of one `method`, if named): each one
    waits, unanswered, in the returned list until the test settles it — `fulfill`/`continue_` each,
    or `release` them."""
    held = []

    def hold(route):        # Playwright wraps a Python function, never a bound builtin
        if method and route.request.method != method:
            route.fallback()
        else:
            held.append(route)

    page.route(pattern, hold)
    return held


def release(page, pattern, held: list) -> None:
    """Let every request still held under `pattern` through, then drop the route.

    `unroute` alone frees the browser's request but never settles the Route: its handler
    coroutine waits for good, and when it is garbage-collected — during a LATER test — its
    cleanup raises outside any event loop, which pytest reports as that test's error.
    """
    for route in held:
        route.continue_()
    page.unroute(pattern)


def watch_requests(page, pattern) -> list[str]:
    """Collect the URL of every request from now on that `pattern` (a compiled regex) finds.
    Returns the list, which keeps filling."""
    seen: list[str] = []
    page.on("request", lambda r: seen.append(r.url) if pattern.search(r.url) else None)
    return seen


#: A desktop noVNC with NOTHING behind it (port 1 refuses at once), like the browser tests'
#: DEAD_SCREEN: a preview then settles on "screen unreachable" instead of waiting out a timeout.
DEAD_DESKTOP = "http://127.0.0.1:1/vnc.html"


def desktop(name: str, vnc: str, *, idle_s: int = 5, ready: bool = True,
            folders: list[dict] | None = None) -> dict:
    """One `/fleet` row as the broker reports it."""
    return {"name": name, "slot": 0, "ready": ready, "stopping": False, "up_s": 300,
            "idle_s": idle_s, "shares": [f["name"] for f in folders or []], "vnc": vnc,
            "folders": folders or []}


class FakeBroker:
    """The desktop broker's two operator operations, answered from a list the test edits."""

    def __init__(self, rows: list[dict]):
        self.desktops = list(rows)
        self.stopped: list[str] = []

    async def __call__(self, _request, op: str, body: dict) -> dict:
        if op == "fleet":
            return {"slots": 2, "idle_limit_s": 1200, "desktops": list(self.desktops)}
        self.stopped.append(body["name"])
        self.desktops = [d for d in self.desktops if d["name"] != body["name"]]
        return {"stopped": True}


def run_desktops(ui, monkeypatch, *rows: dict) -> FakeBroker:
    """Point the fixture console at a desktop service running `rows`."""
    from rsched.web.system import desktops

    broker = FakeBroker(list(rows))
    monkeypatch.setattr(desktops, "_broker", broker)
    ui.server_cfg.desktop_broker_url = "http://127.0.0.1:1"
    ui.server_cfg.desktop_view_url = DEAD_DESKTOP
    return broker


def dated_daily(runs: list[dict]) -> list[dict]:
    """The same records, dated one a day up to yesterday — so "when" reads as the past."""
    start = datetime.now(UTC) - timedelta(days=len(runs) + 1)
    return [{**r, "ts": (start + timedelta(days=i)).isoformat()} for i, r in enumerate(runs)]


#: The operator bearer the fixture console accepts, and the read-only routine tier's.
TOKEN = "ui-test-token"
ROUTINE_TOKEN = "ui-test-routine-token"      # the read-only tier, for the token-gate tier test


def until(cond: Callable[[], object], *, what: str = "condition", page: object = None,
          timeout_s: float = 10, every: float = 0.05) -> None:
    """Poll `cond` until it is truthy, or fail naming what never happened."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if cond():
            return
        if page is None:
            time.sleep(every)
        else:
            page.wait_for_timeout(every * 1000)
    pytest.fail(f"{what} did not land within {timeout_s}s")


def bus_event(page, event: str, **detail) -> None:
    """Dispatch `event` on the console's own bus, as its live stream does for a run transition."""
    page.evaluate("""(detail) => window.dispatchEvent(new CustomEvent('rsched-bus', { detail }))""",
                  {"event": event, **detail})


def round_trip(page) -> None:
    """Send one request from the page and wait for its answer: whatever the page had started before
    it has been seen by then, so a count of requests or a look for a toast is final."""
    page.evaluate("() => fetch('/static/lib/latest.js', { cache: 'no-store' })"
                  ".then((r) => r.text())")


def elapse(page, ms: int) -> None:
    """Let `ms` of the page's own time pass at once: every timer due in it fires, and what they
    asked for has been seen afterwards. The test installs the page's clock before it loads."""
    round_trip(page)          # a read still out may arm the timer being waited for
    page.clock.run_for(ms)
    round_trip(page)


def answer_waiting(ui, qid: str, text: str = "yes", *, slug: str = "uir", **verdict) -> Path:
    """File the operator's answer where the asking routine's next run reads it, as the answer route
    leaves it; returns the file. `verdict` is what became of a proposed change."""
    return atomic_write_json(ui.routine_dir(slug) / "inbox" / f"answer-{qid}.json",
                             {"qid": qid, "text": text, "source": "web", "ts": "t", **verdict})


@contextmanager
def held_requests(page, pattern, *, method: str | None = None):
    """`hold_requests` for the length of a block: the list of requests held so far, released when
    the block ends, however it ends. After it every one of them has its answer, so what the page
    does with a late one can be looked at."""
    held = hold_requests(page, pattern, method=method)
    try:
        yield held
    finally:
        release(page, pattern, held)
    for route in held:
        route.request.response()
