"""The Judge evals panel on Stats: a person labels the claim judge's past objections, and the tally
over the table follows each press (views/stats/judge-evals.js)."""

from __future__ import annotations

from playwright.sync_api import expect

from rsched.measures import judgeevals


def _case(n: int) -> dict:
    return {"id": f"case-{n}", "run_id": f"uir:2026071{n}-100000", "turn": 7,
            "claim": {"id": "d1", "text": f"claim {n}"}, "objection": f"objection {n}",
            "after": {"verdict": "met", "disputed": True}}


def _section(ui, page):
    ui.seed_run("uir", "20260715-100000", "finished", summary="ok")
    page.goto(f"{ui.url}/#/stats")
    return page.locator(".stat-section", has=page.get_by_role("heading", name="Judge evals"))


def test_a_label_is_recorded_and_counted_at_once(ui, ui_page):
    judgeevals.add_cases(ui.routines, [_case(1), _case(2)])
    section = _section(ui, ui_page)
    tally = section.locator("[data-judge-tally]")
    expect(tally).to_have_text("2 cases · 0 judge right · 0 run right · 0 unclear · 2 unlabelled")

    row = section.locator('tr[data-case="case-1"]')
    expect(row).to_contain_text("re-asserted met")
    row.get_by_role("button", name="judge was right").click()
    expect(row.locator("button.active")).to_have_text("judge was right")
    expect(tally).to_have_text("2 cases · 1 judge right · 0 run right · 0 unclear · 1 unlabelled")
    assert judgeevals.labels(ui.routines)["case-1"]["label"] == "judge"

    row.get_by_role("button", name="run was right").click()       # a later press replaces it
    expect(row.locator("button.active")).to_have_text("run was right")
    expect(tally).to_have_text("2 cases · 0 judge right · 1 run right · 0 unclear · 1 unlabelled")
    assert judgeevals.labels(ui.routines)["case-1"]["label"] == "run"


def test_no_case_says_how_to_gather_them(ui, ui_page):
    expect(_section(ui, ui_page)).to_contain_text("no cases collected")
