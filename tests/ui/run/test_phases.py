"""The run rail's phases and plan: each phase with its own instrumentation, the ones a run skipped,
the plan strip only where there is a plan."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from rsched.core.paths import append_jsonl
from ui_helpers import open_rail


def test_phase_graph_shows_phase_instrumentation(ui, ui_page):
    """The run view's phase-graph rail shows per-phase turns/tokens/time from the
    transcript — the instrument panel, not just a highlighted chain. The current phase
    is the run's recorded one (status.json), appended as its own node when the routine
    has no matching stage module."""
    run_dir = ui.seed_run("uir", "20260715-130000", "finished", summary="done", phase="only")
    events = [
        {"ts": "2026-07-15T10:00:00+00:00", "type": "header",
         "payload": {}, "run_id": "uir:20260715-130000"},
        {"ts": "2026-07-15T10:00:30+00:00", "type": "assistant_action", "phase": "only",
         "usage": {"in": 900, "out": 100}, "turn": 1, "payload": {"kind": "util", "say": "x"}},
        {"ts": "2026-07-15T10:02:00+00:00", "type": "assistant_action", "phase": "only",
         "usage": {"in": 500, "out": 100}, "turn": 2,
         "payload": {"kind": "finish", "say": "done", "status": "ok", "summary": "done"}},
    ]
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")

    ui_page.goto(f"{ui.url}/#/run/uir:20260715-130000")
    node = ui_page.locator(".pg-node", has_text="only")
    expect(node.locator(".pg-stats")).to_contain_text("2 turns")
    expect(node.locator(".pg-stats")).to_contain_text("1.6k tok")
    # the turn count and timestamp stack VERTICALLY (.turnmeta) — the timestamp
    # sits under the turn count, not beside it, reclaiming horizontal space for the say text.
    meta = ui_page.locator(".turn .say .turnmeta").first
    expect(meta.locator(".n")).to_contain_text("turn 1")
    expect(meta.locator(".ts")).to_be_visible()


def test_phase_graph_marks_skipped_phases(ui, ui_page):
    """A stage the run jumped over (no turn ever ran under its module) reads 'skipped',
    not checked-off — the diagram never claims work that didn't happen. Nodes come from
    the routine's stage modules, in main.md mention order."""
    run_dir = ui.seed_run("uir", "20260715-133000", "running", phase="act")
    stages = ui.routine_dir("uir") / "stages"
    stages.mkdir(exist_ok=True)
    for name in ("gather", "analyse", "act"):
        (stages / f"{name}.md").write_text(f"# Step: {name}\n", encoding="utf-8")
    (ui.routine_dir("uir") / "main.md").write_text(
        "## Run flow\n1. `stages/gather.md` — g.\n2. `stages/analyse.md` — a.\n"
        "3. `stages/act.md` — x.\n", encoding="utf-8")
    events = [
        {"ts": "2026-07-15T10:00:30+00:00", "type": "assistant_action", "phase": "gather",
         "usage": {"in": 900, "out": 100}, "turn": 1, "payload": {"kind": "util", "say": "x"}},
        {"ts": "2026-07-15T10:01:00+00:00", "type": "assistant_action", "phase": "act",
         "usage": {"in": 500, "out": 100}, "turn": 2, "payload": {"kind": "util", "say": "y"}},
    ]
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")

    ui_page.goto(f"{ui.url}/#/run/uir:20260715-133000")
    expect(ui_page.locator(".pg-node", has_text="gather")).to_have_class("pg-node done")
    skipped = ui_page.locator(".pg-node", has_text="analyse")
    expect(skipped).to_have_class("pg-node done skipped")
    expect(skipped.locator(".pg-stats")).to_have_text("skipped")


def test_the_runs_plan_is_in_view(ui, ui_page):
    """The run's working plan is always in view, drawn as markdown from the file the engine gives
    the prompt, so where the run is in its own plan is seen at a glance (D54)."""
    ui.seed_run("uir", "20260731-090000", "running")
    (ui.routine_dir("uir") / "state").mkdir(parents=True, exist_ok=True)
    (ui.routine_dir("uir") / "state" / "plan.md").write_text(
        "1. [x] gather evidence\n2. [ ] **build the plan strip** — HERE\n3. [ ] write report\n",
        encoding="utf-8")
    ui_page.goto(f"{ui.url}/#/run/uir:20260731-090000")
    strip = ui_page.locator(".plan-strip")
    expect(strip).to_be_visible()
    expect(strip.locator("summary")).to_contain_text("working plan")
    expect(strip.locator(".plan-body")).to_contain_text("build the plan strip")
    # rendered AS markdown (the sanctioned md() path), not raw text
    expect(strip.locator(".plan-body strong")).to_contain_text("build the plan strip")


def test_a_run_without_a_plan_shows_no_strip(ui, ui_page):
    """A run that keeps no plan (a scheduled routine whose spine is its recipe) shows no
    strip — it takes no space rather than rendering an empty box."""
    ui.seed_run("uir", "20260731-093000", "running")
    ui_page.goto(f"{ui.url}/#/run/uir:20260731-093000")
    # the transcript rendering means the view has booted; the strip stays hidden
    expect(ui_page.locator(".runbar")).to_be_visible()
    expect(ui_page.locator(".plan-strip")).to_be_hidden()


def test_the_run_page_calls_its_progression_phases(ui, ui_page):
    """One word for one thing: where a run is in its progression is a PHASE on the page and in its
    class names, while a stage is only a file of the recipe."""
    stages = ui.routine_dir("uir") / "stages"
    stages.mkdir()
    (stages / "gather.md").write_text("# Gather\n", encoding="utf-8")
    (ui.routine_dir("uir") / "main.md").write_text(
        "# recipe\n\n1. `stages/gather.md`\n", encoding="utf-8")
    run_dir = ui.seed_run("uir", "20260715-133000", "running", phase="gather")
    append_jsonl(run_dir / "transcript.jsonl", {
        "ts": "2026-07-15T10:00:30+00:00", "type": "assistant_action", "phase": "gather", "turn": 1,
        "usage": {"in": 900, "out": 100}, "payload": {"kind": "util", "say": "x"}})
    ui_page.goto(f"{ui.url}/#/run/uir:20260715-133000")
    open_rail(ui_page, "phases")
    expect(ui_page.locator('.run-rail .rail-cap[data-rail="phases"]')).to_have_text("phases")
    expect(ui_page.locator(".pg-node", has_text="gather").locator(".pg-stats")).to_be_visible()
    named = ui_page.locator("#view").evaluate("""(view) => [...view.querySelectorAll('*')].flatMap(
      (n) => [...n.classList, ...Object.keys(n.dataset)]).filter((word) => /stage/i.test(word))""")
    assert named == [], f"the run page names a stage: {sorted(set(named))}"
