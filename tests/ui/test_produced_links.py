"""What a run PRODUCED, beyond the run page (D259 item 1): the routine's last-run cell names up to
three of the engine-collected files, each opening its own file, and counts the rest on a link to
the run; the Messages page's summary card lists them all. A run that produced nothing adds no line.
"""

from __future__ import annotations

import json

from playwright.sync_api import expect

from rsched.paths import atomic_write_json

TS = "20261101-160000"


def _run_that_produced(ui, slug: str, names: list[str]) -> None:
    run_dir = ui.seed_run(slug, TS, "finished", summary="the digest went out")
    rows = []
    for name in names:
        path = run_dir / "artifacts" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {name}\n", encoding="utf-8")
        rows.append({"path": f"runs/{TS}/artifacts/{name}", "size": path.stat().st_size,
                     "kind": "artifact"})
    status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    atomic_write_json(run_dir / "status.json", {**status, "deliverables": rows})


def test_the_last_run_cell_names_three_files_and_counts_the_rest(ui, ui_page):
    _run_that_produced(ui, "uir", ["a.md", "b.md", "c.md", "d.md", "e.md"])
    ui_page.goto(f"{ui.url}/#/routines")

    line = ui_page.locator('[data-deliverables="5"]')
    expect(line).to_have_count(1)
    expect(line.locator(".dlv-name")).to_have_text(["a.md", "b.md", "c.md"])
    more = line.get_by_role("link", name="+2 more")
    assert more.get_attribute("href") == f"#/run/uir:{TS}"

    ui_page.get_by_role("button", name="card view").click()
    expect(ui_page.locator('.card [data-deliverables="5"] .dlv-name')).to_have_count(3)


def test_a_name_opens_its_own_file(ui, ui_page):
    _run_that_produced(ui, "uir", ["digest.md"])
    ui_page.goto(f"{ui.url}/#/routines")

    with ui_page.context.expect_page() as tab:
        ui_page.locator(".dlv-name", has_text="digest.md").click()
    assert tab.value.url.startswith("blob:"), tab.value.url


def test_the_summary_card_lists_what_the_run_produced(ui, ui_page, make_routine):
    _run_that_produced(ui, "uir", ["digest.md", "sources.csv"])
    make_routine(slug="quiet")
    ui.seed_run("quiet", TS, "finished", summary="nothing to write today")
    ui_page.goto(f"{ui.url}/#/messages")

    card = ui_page.locator(f'[id="ref-uir:{TS}"]')
    expect(card.locator(".dlv-row")).to_have_count(2)
    expect(card.locator(".dlv-path").first).to_contain_text("digest.md")
    expect(ui_page.locator(f'[id="ref-quiet:{TS}"] .deliverables')).to_have_count(0)
