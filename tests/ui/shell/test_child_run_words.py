"""The console calls a child run a child run, wherever it names one."""

from __future__ import annotations

from playwright.sync_api import expect

from ui_helpers import open_section

_RETIRED = ("sub-workflow", "subtask", "subrun", "spawn")


def test_the_budget_fields_name_child_runs(ui, ui_page):
    open_section(ui, ui_page, "sec-budgets")
    form = ui_page.locator("#sec-budgets + .panel")
    expect(form).to_contain_text("child runs per run")
    expect(form).to_contain_text("child-run depth")
    said = form.evaluate("(p) => p.textContent + [...p.querySelectorAll('[title]')]"
                         ".map((n) => n.title).join(' ')").lower()
    assert [word for word in _RETIRED if word in said] == []


def test_a_run_without_children_says_so(ui, ui_page):
    ui.seed_run("uir", "20260714-070000", "finished", summary="done")
    ui_page.goto(f"{ui.url}/#/run/uir:20260714-070000")
    expect(ui_page.locator(".subruntree")).to_have_text(
        "no child runs yet — each appears here as the run starts it")


def test_a_file_a_child_touched_says_so(ui, ui_page):
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    ui_page.route("**/api/runs/r/files", lambda route: route.fulfill(json={"files": [
        {"path": "a.md", "ops": {"write_file": 1}, "bytes": 3, "sub": True, "servable": False,
         "errors": 0}], "history": []}))
    title = ui_page.evaluate("""async () => {
      const {createFileActivity} = await import('/static/components/rail/file-activity.js');
      const box = document.createElement('div'); document.body.append(box);
      const files = createFileActivity(box, {url: '/api/runs/r/files'});
      await files.refresh?.();
      for (let i = 0; i < 40 && !box.querySelector('.file-row'); i++)
        await new Promise((r) => setTimeout(r, 50));
      return box.querySelector('.file-row').title; }""")
    assert "touched in a child run" in title
