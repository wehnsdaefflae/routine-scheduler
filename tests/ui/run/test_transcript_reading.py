"""Reading a run's transcript: its story and references, tables and lists in its markdown, and the
line that says what a live run is doing."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from ui_helpers import (
    visible_toast,
)


def test_run_transcript_story_and_refer(ui, ui_page):
    """The transcript reads as a story: a phase change draws a labeled divider, an injected
    message's leading `> re …` line renders as a quote chip, and the ↩ on a turn primes the
    composer — the sent text leads with the quoted reference and the chip clears."""
    run_dir = ui.seed_run("uir", "20260715-150000", "finished", summary="done")
    events = [
        {"ts": "2026-07-15T10:00:30+00:00", "type": "assistant_action", "phase": "gather",
         "turn": 1, "usage": {"in": 10, "out": 5},
         "payload": {"kind": "util", "name": "websearch", "args": ["llm jobs"],
                     "say": "Catalog fits — scanning portals.",
                     "note": "portal 1 needs the site: filter — plain queries return noise"}},
        {"type": "observation", "turn": 1,
         "payload": {"kind": "util", "name": "websearch", "exit": 0, "stdout": "3 hits",
                     "truncated": True,
                     "full_output": {"stdout": ".util_outputs/20260715-150000/t1-websearch.out",
                                     "stdout_chars": 41234}}},
        {"ts": "2026-07-15T10:01:30+00:00", "type": "assistant_action", "phase": "report",
         "turn": 2, "usage": {"in": 10, "out": 5},
         "payload": {"kind": "write_file", "path": "artifacts/r.md",
                     "say": "Hits are solid — writing the report."}},
        {"type": "user_injection",
         "payload": {"text": "> re turn 1 (util websearch): Catalog fits — scanning "
                             "portals.\n\nlook deeper"}},
    ]
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(e) + "\n" for e in events)

    ui_page.goto(f"{ui.url}/#/run/uir:20260715-150000")
    dividers = ui_page.locator(".phase-divider")
    expect(dividers).to_have_count(2)
    expect(dividers.nth(0)).to_have_text("gather")
    expect(dividers.nth(1)).to_have_text("report")
    # a captured note renders as its own 📌 line inside the turn box
    expect(ui_page.locator(".turn .note")).to_contain_text("portal 1 needs the site: filter")
    # a truncated util observation says where the full output was saved (lib/output-notes.js),
    # so a reader of the run knows the elided middle still exists on disk
    obs = ui_page.locator(".obs-collapse").first
    obs.locator("summary").click()
    expect(obs).to_contain_text(".util_outputs/20260715-150000/t1-websearch.out")
    expect(obs).to_contain_text("41234 chars")
    # the injected message renders its reference line as a chip, body clean
    injection = ui_page.locator(".ev.injection")
    expect(injection.locator(".reply-ref")).to_contain_text("turn 1 (util websearch)")
    expect(injection).to_contain_text("user: look deeper")

    # ↩ on turn 1 primes the composer chip (label + the say as snippet)…
    ui_page.locator(".turn .refer-btn").first.click()
    ref = ui_page.locator(".composer-ref")
    expect(ref).to_be_visible()
    expect(ref).to_contain_text("turn 1 (util websearch): Catalog fits — scanning portals.")
    # …and the continued-run message leads with the quoted reference line (F233: a terminal
    # run's input always continues THIS run — there is no queue mode to select).
    ui_page.locator('textarea[placeholder^="message…"]').fill("dig into that result")
    ui_page.get_by_role("button", name="send", exact=True).click()
    expect(visible_toast(ui_page)).to_contain_text("continue the conversation")
    expect(ref).to_be_hidden()                      # sent — the chip clears
    sent = [json.loads(m.read_text(encoding="utf-8"))
            for m in (ui.routine_dir("uir") / "inbox").glob("msg-*.json")]
    assert any(d["text"] == "> re turn 1 (util websearch): Catalog fits — scanning "
                            "portals.\n\ndig into that result" for d in sent)


def test_md_tables_and_blockquotes_render(ui, ui_page):
    """The one sanctioned innerHTML pathway renders GFM pipe tables (reusing table.list)
    and > blockquotes on block surfaces — here the finish summary, the most-read one.
    Inline transforms still run inside cells; a table without a valid |---| separator
    stays literal text (the malformed-input contract)."""
    summary = (
        "## Digest\n\n"
        "| portal | hits | best |\n"
        "| --- | ---: | --- |\n"
        "| freelance.de | 12 | **9** |\n"
        "| gulp | 3 | 7 |\n\n"
        "> re yesterday: the floor stays at 80.\n"
        "> Flag anything above 110 anyway.\n\n"
        "| not | a table |\n"
        "plain prose right after it\n")
    run_dir = ui.seed_run("uir", "20260716-090000", "finished", summary="done")
    finish = {"ts": "2026-07-16T09:05:00+00:00", "type": "finish", "turns": 3,
              "usage_total": {"in": 10, "out": 5},
              "payload": {"status": "ok", "summary": summary, "authored": True}}
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(finish) + "\n")

    ui_page.goto(f"{ui.url}/#/run/uir:20260716-090000")
    banner = ui_page.locator(".finish-banner")
    table = banner.locator("table.list")
    expect(table).to_have_count(1)                          # the malformed one did NOT parse
    expect(table.locator("th").nth(0)).to_have_text("portal")
    expect(table.locator("tbody tr")).to_have_count(2)
    expect(table.locator("tbody tr").nth(0)).to_contain_text("freelance.de")
    expect(table.locator("strong")).to_have_text("9")       # inline md runs inside cells
    quote = banner.locator("blockquote")
    expect(quote).to_contain_text("re yesterday: the floor stays at 80.")
    expect(quote).to_contain_text("Flag anything above 110 anyway.")
    expect(banner).to_contain_text("| not | a table |")     # literal text, pipes intact


def test_md_ordered_lists_enumerate_sequentially(ui, ui_page):
    """An ordered list shows the numbers its author wrote, also when blank lines split it into
    several lists and when it does not start at 1 (F266)."""
    summary = (
        "## Steps\n\n"
        "1. first step\n"
        "2. second step\n"
        "3. third step\n\n"
        "Then, separated by blank lines:\n\n"
        "1. alpha\n\n"
        "2. beta\n\n"
        "3. gamma\n")
    run_dir = ui.seed_run("uiol", "20260716-091000", "finished", summary="done")
    finish = {"ts": "2026-07-16T09:12:00+00:00", "type": "finish", "turns": 3,
              "usage_total": {"in": 10, "out": 5},
              "payload": {"status": "ok", "summary": summary, "authored": True}}
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(finish) + "\n")

    ui_page.goto(f"{ui.url}/#/run/uiol:20260716-091000")
    banner = ui_page.locator(".finish-banner")
    # The contiguous list is one <ol> whose items carry values 1,2,3.
    contiguous = banner.locator("ol").first
    expect(contiguous.locator("li")).to_have_count(3)
    for idx, val in enumerate(("1", "2", "3")):
        expect(contiguous.locator("li").nth(idx)).to_have_attribute("value", val)
    # The blank-line-separated items each become their own <ol start=N> — the second item is
    # NOT re-numbered "1": its single <li> carries value 2, the third value 3.
    li_beta = banner.locator('li[value="2"]', has_text="beta")
    expect(li_beta).to_have_count(1)
    li_gamma = banner.locator('li[value="3"]', has_text="gamma")
    expect(li_gamma).to_have_count(1)


def test_run_waiting_line_names_the_executing_action(ui, ui_page):
    """The line at the bottom says what the run waits on: the action it is executing until its
    observation lands, the model after that (F170)."""
    run_dir = ui.seed_run("uiwait", "20260715-160000", "running")
    events = [
        {"type": "assistant_action", "turn": 1,
         "payload": {"kind": "util", "name": "websearch", "say": "searching"}},
        {"type": "observation", "turn": 1,
         "payload": {"kind": "util", "name": "websearch", "exit": 0, "stdout": "ok"}},
        {"type": "assistant_action", "turn": 2,
         "payload": {"kind": "util", "name": "pytest-run", "say": "gating"}},
    ]
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as fh:
        fh.writelines(json.dumps(e) + "\n" for e in events)

    ui_page.goto(f"{ui.url}/#/run/uiwait:20260715-160000")
    waiting = ui_page.locator(".busy", has_text="running util")
    expect(waiting).to_be_visible()
    expect(waiting).to_contain_text("running util pytest-run…")


def test_compression_measurement_in_transcript(ui, ui_page):
    """The engine's lossless output compression reports on the observation it shaped — what it
    did, with which engine, and the estimated saving — for the operator, never the model."""
    run = ui.seed_run("uir", "20260910-120000", "finished")
    events = [
        {"type": "assistant_action", "turn": 1,
         "payload": {"kind": "script", "name": "sample", "say": "Read the logs"}},
        {"type": "observation", "turn": 1,
         "payload": {"kind": "script", "name": "sample", "exit": 0, "stdout": "sample output",
                     "compression": {"status": "applied", "kind": "json",
                                     "baseline_chars": 8000, "candidate_chars": 2000,
                                     "estimated_tokens_saved": 1500, "elapsed_ms": 1.5}}},
    ]
    with (run / "transcript.jsonl").open("a") as f:
        f.writelines(json.dumps(e) + "\n" for e in events)
    ui_page.goto(f"{ui.url}#/run/uir:20260910-120000")
    expect(ui_page.locator(".transcript")).to_contain_text("compression: applied json")
    expect(ui_page.locator(".transcript")).to_contain_text("1500 tokens potentially saved (estimate)")
