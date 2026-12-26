"""A decision card leads with the classes of the run that asked."""

from __future__ import annotations

import json

from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json


def _run_with_attention(ui, slug: str, ts: str) -> None:
    """A finished run carrying a met goal, a partial finish and a health event."""
    run_dir = ui.seed_run(slug, ts, "finished", summary="the digest went out")
    status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    status.update({
        "outcome": "partial",
        "goals": [{"id": "b1", "text": "the weekly digest is published",
                   "status": "met", "evidence": "artifacts/digest-2026-w47.md, 1.4 kB"}],
    })
    atomic_write_json(run_dir / "status.json", status)
    stream = ui.routines / ".control" / "health-events.jsonl"
    stream.parent.mkdir(parents=True, exist_ok=True)
    stream.write_text(json.dumps({"run_id": f"{slug}:{ts}", "event": "endpoint_down",
                                  "detail": "the mail endpoint refused twice"}) + "\n",
                      encoding="utf-8")


def test_a_decision_card_leads_with_its_asking_runs_classes(ui, ui_page):
    """The Decisions card's context opens with the asking run's rows — a met goal here — and
    never repeats the card's own ask as a row of its context."""
    ts = "20261101-164000"
    run_dir = ui.seed_run("uir", ts, "finished", summary="asked about the venue")
    status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    status["goals"] = [{"id": "b1", "text": "the shortlist is drafted", "status": "met",
                        "evidence": "artifacts/shortlist.md"}]
    atomic_write_json(run_dir / "status.json", status)
    ui.seed_question("uir", f"q-{ts}-1", "Which venue should I book?", asked=ts,
                     options=["hall", "garden"])
    ui_page.goto(f"{ui.url}/#/questions")

    card = ui_page.locator(".question-item", has_text="Which venue should I book?")
    block = card.locator(".att-block")
    expect(block).to_have_count(1)
    expect(block).to_contain_text("the shortlist is drafted")
    expect(block).not_to_contain_text("Which venue")
