"""The run rail's JOBS section (views/run/job.js, docs/jobs.md)."""

from __future__ import annotations

import yaml
from playwright.sync_api import expect

from rsched.fleet import jobs

TS = "20261012-090000"
OTHER_TS = "20261011-090000"


def _keep_jobs(ui, *, ledger: dict, rows: list[dict], slug: str = "uir"):
    """Turn the job layer on for `slug` and write the store the way the engine leaves it."""
    d = ui.routine_dir(slug)
    cfg = yaml.safe_load((d / "routine.yaml").read_text())
    cfg["capabilities"] = {**(cfg.get("capabilities") or {}), "jobs": "on"}
    (d / "routine.yaml").write_text(yaml.safe_dump(cfg))
    jobs.save(d, {"version": 1, "deleted": [], "run": ledger, "jobs": rows})
    return d


def _open_now(run_id: str) -> dict:
    return {"run_id": run_id, "started": "2026-10-12T09:00:00+02:00", "open": "acme",
            "due": [{"id": "acme", "why": ["its quiet days are up"]}], "done": {}}


ACME = {"id": "acme", "title": "ACME consulting", "state": "active",
        "brief": "the consulting engagement with the ACME working group",
        "workspace": "jobs/acme"}


def test_a_live_run_shows_the_job_it_is_working_on(ui, ui_page):
    _keep_jobs(ui, ledger=_open_now(f"uir:{TS}"), rows=[ACME])
    ui.seed_run("uir", TS, "running", summary="")

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{TS}")
    row = ui_page.locator("[data-run-job='acme']")
    expect(row).to_be_visible()
    expect(row).to_contain_text("ACME consulting")
    expect(row).to_contain_text("working on it now")
    expect(row).to_contain_text("the consulting engagement with the ACME working group")
    # and it is a foldable rail section like every other
    expect(ui_page.locator('.run-rail .rail-cap[data-rail="jobs"]')).to_be_visible()


def test_a_job_this_run_checkpointed_shows_its_outcome(ui, ui_page):
    ledger = {"run_id": f"uir:{TS}", "open": "", "due": [{"id": "acme", "why": ["due"]}],
              "done": {"acme": "advanced"}}
    _keep_jobs(ui, ledger=ledger, rows=[{
        **ACME,
        "last": {"run": f"uir:{TS}", "at": "2026-10-12T09:30:00+02:00", "outcome": "advanced",
                 "summary": "AP 3.4 revised and sent"}}])
    ui.seed_run("uir", TS, "finished", summary="done")

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{TS}")
    row = ui_page.locator("[data-run-job='acme']")
    expect(row).to_contain_text("advanced")
    expect(row).to_contain_text("AP 3.4 revised and sent")
    expect(row).not_to_contain_text("working on it now")


def test_an_older_run_reports_what_it_did_not_what_is_open_now(ui, ui_page):
    """The store is the ROUTINE's; the rail is a RUN's. A page opened on yesterday's run must
    not claim the job today's run has open — it reports the entry its own run id left."""
    _keep_jobs(ui, ledger=_open_now(f"uir:{TS}"), rows=[{
        **ACME,
        "history": [{"run": f"uir:{OTHER_TS}", "at": "2026-10-11T09:30:00+02:00",
                     "outcome": "deferred", "summary": "waits on the funder's reply"}]}])
    ui.seed_run("uir", TS, "running", summary="")
    ui.seed_run("uir", OTHER_TS, "finished", summary="done")

    ui_page.set_viewport_size({"width": 1425, "height": 900})
    ui_page.goto(f"{ui.url}/#/run/uir:{OTHER_TS}")
    row = ui_page.locator("[data-run-job='acme']")
    expect(row).to_contain_text("deferred")
    expect(row).to_contain_text("waits on the funder's reply")
    expect(row).not_to_contain_text("working on it now")
