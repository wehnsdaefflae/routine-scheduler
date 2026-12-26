"""Recipe health in a routine's development view: each version's runs side by side, the version that
did worse and its rollback, and the tallies of its reminders and assists."""

from __future__ import annotations

from playwright.sync_api import expect

from helpers import seed_local_reminders, write_usage_stream
from run_builders import git_in
from ui_helpers import confirm_modal, unfold, visible_toast


def _git(d, *args, date="2026-07-01T10:00:00+00:00"):
    git_in(d, *args, date=date)
    return git_in(d, "rev-parse", "HEAD", check=False).stdout.strip()


def test_recipe_health_untracked_note(ui, ui_page):
    """The fixture routine has no git history — the card says so instead of pretending."""
    ui_page.goto(f"{ui.url}/#/changes/uir")
    expect(ui_page.get_by_text("recipe versions aren't tracked")).to_be_visible()


def test_recipe_health_buckets_regression_and_rollback(ui, ui_page):
    """A versioned routine shows its version buckets; a clearly-worse newest version
    raises the regression banner; the roll-back button restores the recipe on disk."""
    d = ui.routine_dir("uir")
    _git(d, "init", "-q")
    (d / "main.md").write_text("# recipe v1\n", encoding="utf-8")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "scaffold", date="2026-07-01T10:00:00+00:00")
    (d / "main.md").write_text("# recipe v2 (improver)\n", encoding="utf-8")
    _git(d, "add", "-A")
    v2 = _git(d, "commit", "-qm", "recipe: sharpen the scan",
              date="2026-07-10T10:00:00+00:00")
    write_usage_stream(ui.routines, [
        # five clean legacy runs under v1 (date-mapped) …
        *[{"routine": "uir", "run_id": f"uir:2026070{i}-070000", "depth": 0,
           "status": "ok", "turns": 8, "tokens": 4000,
           "ts": f"2026-07-0{i}T07:10:00+00:00"} for i in range(2, 7)],
        # … then three stamped failures under v2 → fail rate 0 → 1 (≥ +0.4): flagged
        *[{"routine": "uir", "run_id": f"uir:2026071{i}-070000", "depth": 0,
           "status": "failed", "turns": 8, "tokens": 4000, "recipe_commit": v2,
           "asks_deferred": 1, "ts": f"2026-07-1{i}T07:10:00+00:00"} for i in (1, 2, 3)],
    ])

    # the production page says it in one line, in the summons tone, and leads to the banner
    ui_page.goto(f"{ui.url}/#/routine/uir")
    line = ui_page.locator("[data-dev-line]")
    expect(line.locator("[data-recipe-flag]")).to_have_text("recipe regression flagged")
    expect(line).to_have_class("dev-line summons")
    unfold(ui_page)
    expect(ui_page.locator(".panel.err", has_text="possible regression")).to_have_count(0)
    line.click()

    banner = ui_page.locator(".panel.err", has_text="possible regression")
    expect(banner).to_contain_text("recipe: sharpen the scan")
    expect(banner).to_contain_text("fail rate jumped")
    expect(ui_page.locator("tr", has_text="recipe: sharpen the scan")).to_contain_text("current")
    expect(ui_page.locator("tr", has_text="scaffold")).to_contain_text("date-mapped")

    ui_page.get_by_role("button", name="↩ roll back this change").click()
    confirm_modal(ui_page, "roll back")
    expect(visible_toast(ui_page)).to_contain_text("recipe rolled back")
    assert (d / "main.md").read_text(encoding="utf-8") == "# recipe v1\n"
    # the revert is itself the new current version — the card re-rendered onto it
    expect(ui_page.locator("tr", has_text="recipe: revert to pre-")).to_contain_text("current")


def test_recipe_health_shows_the_process_overhead_median_per_version(ui, ui_page):
    """The version table carries the median share of a run that went to its own process, with the
    fleet bar as its reference: a version over the bar is marked, and one nothing measured says
    nothing rather than showing the best possible figure (R4095)."""
    d = ui.routine_dir("uir")
    _git(d, "init", "-q")
    (d / "main.md").write_text("# recipe v1\n", encoding="utf-8")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "scaffold", date="2026-07-01T10:00:00+00:00")
    (d / "main.md").write_text("# recipe v2 (improver)\n", encoding="utf-8")
    _git(d, "add", "-A")
    v2 = _git(d, "commit", "-qm", "recipe: cut the bookkeeping",
              date="2026-07-10T10:00:00+00:00")

    def run(i: int, day: str, share: float | None, commit: str = "") -> dict:
        rec = {"routine": "uir", "run_id": f"uir:{day}{i}-070000", "depth": 0, "status": "ok",
               "turns": 8, "tokens": 4000, "ts": f"{day[:4]}-{day[4:6]}-{day[6:]}T0{i}:10:00+00:00"}
        if commit:
            rec["recipe_commit"] = commit
        if share is not None:
            process = round(share * 40)
            rec["quality"] = {"overhead": {"task": 40 - process, "process": process,
                                           "friction": 0, "by_rule": 0, "process_share": share}}
        return rec

    write_usage_stream(ui.routines, [
        # v1 (date-mapped): unmeasured runs — the version has nothing to report
        *[run(i, "20260702", None) for i in (1, 2, 3)],
        # v2: a median of 0.55, well over the 0.27 bar
        *[run(i, "20260711", s, v2) for i, s in enumerate((0.5, 0.6, 0.55), start=1)],
    ])

    ui_page.goto(f"{ui.url}/#/changes/uir")
    head = ui_page.locator("table.list thead th", has_text="med. process")
    expect(head).to_have_count(1)

    current = ui_page.locator("tr", has_text="recipe: cut the bookkeeping")
    expect(current).to_have_count(1)
    cell = current.locator('td[data-label="med. process"]')
    expect(cell).to_have_count(1)
    expect(cell).to_have_text("55%")
    over = cell.locator(".health-over")
    expect(over).to_have_count(1)
    expect(over).to_have_attribute("title", "median of 3 measured run(s) of this version · bar 27%")

    unmeasured = ui_page.locator("tr", has_text="scaffold").locator(
        'td[data-label="med. process"]')
    expect(unmeasured).to_have_count(1)
    expect(unmeasured).to_have_text("—")
    expect(unmeasured.locator(".health-over")).to_have_count(0)


def test_recipe_health_dashes_a_volume_no_run_recorded(ui, ui_page):
    """The served median is 0 with nothing behind it, which would read as the leanest version."""
    d = ui.routine_dir("uir")
    _git(d, "init", "-q")
    (d / "main.md").write_text("# recipe v1\n", encoding="utf-8")
    _git(d, "add", "-A")
    _git(d, "commit", "-qm", "scaffold")
    (d / "main.md").write_text("# recipe v2\n", encoding="utf-8")
    _git(d, "add", "-A")
    v2 = _git(d, "commit", "-qm", "recipe: measure it", date="2026-07-10T10:00:00+00:00")
    run = {"routine": "uir", "depth": 0, "status": "ok", "turns": 8, "tokens": 4000}
    write_usage_stream(ui.routines, [
        {**run, "run_id": "uir:20260702-070000", "ts": "2026-07-02T07:10:00+00:00"},
        {**run, "run_id": "uir:20260711-070000", "ts": "2026-07-11T07:10:00+00:00",
         "recipe_commit": v2, "volume": 5000},
        {**run, "run_id": "uir:20260712-070000", "ts": "2026-07-12T07:10:00+00:00",
         "recipe_commit": v2}])
    ui_page.goto(f"{ui.url}/#/changes/uir")

    def volume(change):
        return ui_page.locator("tr", has_text=change).locator('td[data-label="med. volume"]')

    expect(volume("recipe: measure it")).to_have_text("5.0k")
    expect(volume("recipe: measure it")).to_have_attribute(
        "title", "median of 1 run(s) of this version that recorded a volume")
    expect(volume("scaffold")).to_have_text("—")


def test_cautions_table_shows_the_tallies_and_deletes_a_local_reminder(ui, ui_page):
    """What each reminder and assist cost and caught is readable where a person decides whether it
    earns its turn, and a local reminder, which a run writes with no approval, is removed there
    too."""
    from rsched.core.paths import atomic_write_json
    from rsched.reminders import store

    d = ui.routine_dir("uir")
    (d / "state").mkdir(parents=True, exist_ok=True)
    seed_local_reminders(d, [store.Reminder(
        id="rem-mv", regex="^util:fs-ops mv ", description="it overwrites the destination",
        scope="local", created_run="r:1",
        stats={**store.blank_stats(), "fires": 3, "could_not": 2})], {})
    # the assist tally keeps the same stat fields a reminder's does (D239), and the row shows
    # the four outcome labels beside `fires` — a turn-costing hold with nothing but a count
    # cannot be reviewed for precision at all
    atomic_write_json(d / "state" / "assists.json",
                      {"git-checkpoint/before-the-first-repo-edit":
                       {"fires": 4, "could_not": 3, "would_have": 1, "did": 0, "didnt": 0}})

    ui_page.goto(f"{ui.url}/#/changes/uir")
    expect(ui_page.get_by_text("it overwrites the destination")).to_be_visible()
    key_cell = ui_page.locator('td[title="git-checkpoint/before-the-first-repo-edit"]')
    expect(key_cell).to_have_count(1)
    expect(key_cell).to_be_visible()
    assist_row = ui_page.locator("tr", has=key_cell)
    expect(assist_row).to_have_count(1)
    # fires, then could_not / would_have / did / didnt — an unlabelled column reads as a dash
    expect(assist_row.locator("td.num")).to_have_text(["4", "3", "1", "—", "—"])

    ui_page.get_by_role("button", name="delete").first.click()
    ui_page.get_by_role("button", name="delete", exact=True).last.click()
    expect(ui_page.get_by_text("it overwrites the destination")).to_have_count(0)
    assert store.load_local(d)[0] == []
