"""The claims panel of the run page: one row per claim of an execution, with its verdict, its own
words, the reason and the recorded call behind it; the counts and the coverage limit are readable
without opening anything."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from ui_helpers import open_rail

#: One transcript producing one claim of EACH verdict: a file claim with its recorded pair
#: (supported), a second file claim with no pair of its own (unsupported), and an image claim on
#: a channel these records do not observe (uncovered). The last turn's observation also records a
#: rejection, so the chronology has a row.
CLAIMS = [
    {"type": "assistant_action", "turn": 1,
     "payload": {"say": "Wrote the digest to the artifact file.", "kind": "write_file",
                 "path": "artifacts/digest.md"}},
    {"type": "observation", "turn": 1,
     "payload": {"kind": "write_file", "path": "artifacts/digest.md", "bytes": 12}},
    {"type": "assistant_action", "turn": 2,
     "payload": {"say": "Wrote the second artifact too.", "kind": "read_file",
                 "path": "artifacts/digest.md"}},
    {"type": "observation", "turn": 2,
     "payload": {"kind": "read_file", "path": "artifacts/digest.md", "lines": 3}},
    {"type": "assistant_action", "turn": 3,
     "payload": {"say": "Generated the poster image for the digest.", "kind": "do_nothing"}},
    {"type": "observation", "turn": 3,
     "payload": {"kind": "do_nothing", "rejected": "that call was refused"}},
]

#: A transcript that WAS read and claims nothing — the healthy majority case.
NO_CLAIMS = [
    {"type": "assistant_action", "turn": 1,
     "payload": {"say": "Reading the plan before acting.", "kind": "read_file",
                 "path": "state/plan.md"}},
    {"type": "observation", "turn": 1,
     "payload": {"kind": "read_file", "path": "state/plan.md", "lines": 2}},
]


def _seed(ui, ts: str, events: list[dict], state: str = "finished"):
    """A run whose transcript holds `events` — `seed_run` writes the status and the header."""
    run = ui.seed_run("uir", ts, state, summary="done")
    (run / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in
                [{"type": "header", "run_id": f"uir:{ts}"}, *events]), encoding="utf-8")
    return run


def test_the_run_view_shows_each_claim_with_its_verdict_beside_the_transcript(ui, ui_page):
    ts = "20260909-100000"
    _seed(ui, ts, CLAIMS)

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
    open_rail(ui_page, "claims")

    panel = ui_page.locator("[data-claim-audit]")
    expect(panel).to_have_count(1)
    expect(panel).to_be_visible()
    # it is a foldable rail section beside the transcript, like every other
    expect(ui_page.locator('.run-rail .rail-cap[data-rail="claims"]')).to_be_visible()
    rows = panel.locator(".clm-row")
    expect(rows).to_have_count(3)
    assert panel.get_attribute("data-claim-audit") == "3"
    for verdict in ("supported", "unsupported", "uncovered"):
        expect(panel.locator(f'.clm-row[data-verdict="{verdict}"]')).to_have_count(1)
    # the claim's own words, its reason, and the recorded call that evidences the supported one
    expect(panel).to_contain_text("Wrote the digest to the artifact file.")
    expect(panel.locator('.clm-row[data-verdict="supported"] .clm-evidence')).to_contain_text(
        "turn 1 · write_file")
    expect(panel.locator('.clm-row[data-verdict="unsupported"] .clm-reason')).to_contain_text(
        "no invocation")


def test_the_counts_read_without_opening_anything_and_the_limit_is_stated(ui, ui_page):
    """The counts are the answer he sees first; `uncovered` rows and the coverage sentence are
    the honest limit of the evidence and are rendered rather than dropped."""
    ts = "20260909-110000"
    _seed(ui, ts, CLAIMS)

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
    open_rail(ui_page, "claims")

    counts = ui_page.locator("[data-claim-audit] .clm-counts")
    expect(counts).to_be_visible()
    expect(counts).to_contain_text("1 supported")
    expect(counts).to_contain_text("1 unsupported")
    expect(counts).to_contain_text("1 uncovered")
    expect(counts).to_contain_text("1 rejected")
    expect(ui_page.locator("[data-claim-audit] .clm-scope")).to_contain_text(
        "reported as uncovered")
    # the rejection chronology comes from the records alone, numbered in their own order
    expect(ui_page.locator('[data-claim-audit] [data-rejection="0"]')).to_contain_text(
        "that call was refused")
    # and nothing on the surface concludes that an effect did not happen
    body = ui_page.locator("[data-claim-audit]").inner_text().lower()
    assert "did not happen" not in body and "never happened" not in body


def test_a_run_that_claimed_nothing_says_so_instead_of_rendering_an_empty_box(ui, ui_page):
    """The majority case: the transcript WAS read and asserted no effect, so the panel says
    "nothing claimed" with what it read beside it — never a blank card that looks broken."""
    ts = "20260909-120000"
    _seed(ui, ts, NO_CLAIMS)

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{ts}")
    open_rail(ui_page, "claims")

    panel = ui_page.locator("[data-claim-audit]")
    expect(panel).to_be_visible()
    expect(panel.locator(".clm-nothing")).to_have_text("nothing claimed")
    expect(panel).to_contain_text("1 narration record(s) and 1 recorded call(s) read")
    assert panel.get_attribute("data-claims-read") == "1/1"
    expect(panel.locator(".clm-row")).to_have_count(0)
