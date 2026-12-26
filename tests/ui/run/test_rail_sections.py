"""What the sections of the run rail share, whichever part of the run they show: one appears only once
a read finds something for it, keeps itself current only while its page is open, and sets its rows
apart from each other."""

from __future__ import annotations

import json
import re

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json, read_json
from rsched.fleet import jobs
from ui_helpers import configure, open_rail, round_trip, until, watch_requests
from viewports import PHONE, WIDE

TS = "20260907-130000"
RUN = f"uir:{TS}"

#: The sections only some runs have, by the name their caption carries, and the read that decides.
READS = {
    "claims": re.compile(rf"/api/runs/{RUN}/claims$"),
    "prompt": re.compile(rf"/api/runs/{RUN}$"),
    "deliverables": re.compile(rf"/api/runs/{RUN}$"),
    "oversight": re.compile(rf"/api/runs/{RUN}$"),
    "jobs": re.compile(r"/api/routines/uir/jobs$"),
    "scripts": re.compile(r"/api/routines/uir/scripts$"),
}
#: Past the longest wait between two reads of a section.
POLL_MS = 6000


def _full_run(ui, state: str) -> None:
    """A run with something for every section that polls, and two rows in each that lists rows."""
    run = ui.seed_run("uir", TS, state)
    atomic_write_json(run / "status.json", {
        **read_json(run / "status.json"), "prompt_segments": {"harness": 7000, "digest": 600}})
    claim = {"type": "assistant_action", "turn": 1, "payload": {
        "say": "Wrote the digest to the artifact file.", "kind": "write_file",
        "path": "artifacts/digest.md"}}
    with (run / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(claim) + "\n")
    configure(ui, capabilities={"actions": [], "utils": [], "jobs": "on"})
    due = [{"id": name, "why": ["due"]} for name in ("ards", "doc")]
    jobs.save(ui.routine_dir("uir"), {
        "version": 1, "deleted": [],
        "run": {"run_id": RUN, "open": "ards", "due": due, "done": {}},
        "jobs": [{"id": name, "title": name, "state": "active", "brief": f"the {name} job",
                  "workspace": f"jobs/{name}"} for name in ("ards", "doc")]})
    (ui.routine_dir("uir") / "scripts" / "tidy_up.py").write_text(
        '"""tidy-up — delete the temp files."""\n', encoding="utf-8")


def test_a_run_with_nothing_for_a_section_gains_none(ui, ui_page):
    """A card that is always there and always empty teaches a reader to skip the place it would
    matter; so once every deciding read has answered, the rail holds none of these captions."""
    for script in (ui.routine_dir("uir") / "scripts").glob("*.py"):
        script.unlink()
    ui.seed_run("uir", TS, "finished", summary="nothing was due")
    answered = []
    ui_page.on("requestfinished", lambda r: answered.append(r.url))
    ui_page.goto(f"{ui.url}/#/run/{RUN}")
    until(lambda: all(any(p.search(u) for u in answered) for p in READS.values()),
          what="every section's read", page=ui_page)
    round_trip(ui_page)
    expect(ui_page.locator('.run-rail .rail-cap[data-rail="artifacts"]')).to_be_visible()
    captions = ui_page.locator(".run-rail .rail-cap").evaluate_all(
        "caps => caps.filter(c => c.offsetParent).map(c => c.dataset.rail)")
    assert not READS.keys() & set(captions), captions


def test_a_sections_reads_repeat_while_the_page_is_open_and_end_with_it(ui, ui_page):
    """The claims, the prompt and the jobs of a live run move, so each is read again; a routine's
    scripts change only with its recipe, so they are read once. Leaving ends them all: a poller
    that outlived its view would ask about this run for the rest of the session."""
    _full_run(ui, "running")
    ui_page.clock.install()
    ui_page.goto(f"{ui.url}/#/run/{RUN}")
    for name in ("claims", "prompt", "jobs", "scripts"):
        ui_page.locator(f'.run-rail .rail-cap[data-rail="{name}"]').wait_for()
    again = watch_requests(ui_page, re.compile("/api/"))
    ui_page.clock.run_for(POLL_MS)
    until(lambda: all(any(READS[n].search(u) for u in again) for n in ("claims", "prompt", "jobs")),
          what="the next read of each live section", page=ui_page)
    assert not [u for u in again if READS["scripts"].search(u)], "the scripts were read again"

    ui_page.evaluate("location.hash = '#/help'")
    expect(ui_page.locator("#view h1")).to_have_text("Help")
    round_trip(ui_page)
    leaked = watch_requests(ui_page, re.compile(r"/api/(runs|routines/uir)"))
    ui_page.clock.run_for(2 * POLL_MS)
    round_trip(ui_page)
    assert not leaked, f"read for a run nobody is looking at: {leaked}"


def test_the_rows_of_a_section_are_ruled_apart(ui, ui_page):
    """Rows with nothing between them read as one run-on paragraph. The rule comes from the
    stylesheet, so it is read as computed: every row but the first carries it."""
    _full_run(ui, "finished")
    ui_page.set_viewport_size(WIDE)
    ui_page.goto(f"{ui.url}/#/run/{RUN}")
    open_rail(ui_page, "scripts")
    for row in ("[data-run-job]", "[data-run-script]"):
        rows = ui_page.locator(row)
        expect(rows).to_have_count(2)
        ruled = rows.evaluate_all("rs => rs.map(r => getComputedStyle(r).borderTopWidth)")
        assert ruled == ["0px", "1px"], f"{row}: {ruled}"
        assert rows.nth(1).get_attribute("style") is None


def test_the_last_section_can_be_scrolled_clear_of_the_phone_bar(ui, ui_page):
    """The phone's bottom bar is fixed over the page: at the end of the page the last row of the
    last section is what a tap there reaches, not the bar."""
    _full_run(ui, "finished")
    ui_page.set_viewport_size(PHONE)
    ui_page.goto(f"{ui.url}/#/run/{RUN}")
    ui_page.locator(".run-rail > summary", has_text="What this run made").click()   # folded here
    open_rail(ui_page, "scripts")
    expect(ui_page.locator("[data-run-script]")).to_have_count(2)
    over = ui_page.evaluate("""() => {
      window.scrollTo(0, document.body.scrollHeight);
      const last = [...document.querySelectorAll('[data-run-script]')].at(-1);
      const r = last.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + r.width / 2, r.bottom - 2);
      return last.contains(hit) ? '' : (hit?.className || hit?.tagName || 'nothing');
    }""")
    assert not over, f"the last script row lies under {over}"
