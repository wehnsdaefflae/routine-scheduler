"""Did a change help? Changes are found from the runs' own fingerprints and judged on correctness,
completeness and effectiveness, per routine and pooled over the fleet, with nothing declared and
nothing reverted; and a recipe says whether its current version has runs enough to be judged."""

from __future__ import annotations

from helpers import measured_run, write_usage_stream
from rsched.core import memo
from rsched.measures.changes import effects
from rsched.measures.changes.model_fit import model_fit
from usage_rows import commit_recipe


def _home(tmp_path, records, *slugs):
    home = tmp_path / "routines"
    for slug in slugs or ("digest",):
        (home / slug).mkdir(parents=True, exist_ok=True)
        (home / slug / "routine.yaml").write_text("slug: x\n", encoding="utf-8")
    write_usage_stream(home, records)
    memo.reset()
    return home


def test_a_recipe_change_that_costs_more_and_delivers_less_is_a_regression(tmp_path):
    """Two dimensions worse and none better."""
    runs = ([measured_run(i) for i in range(1, 6)]
            + [measured_run(i, recipe="c2", volume=9_000_000, met=1) for i in range(6, 11)])
    (change,) = effects.changes(_home(tmp_path, runs))["routines"]["digest"]
    assert change["what"] == [{"kind": "recipe", "name": "", "from": "c1", "to": "c2"}]
    assert (change["runs_before"], change["runs_after"]) == (5, 5)
    assert change["dimensions"] == {"correctness": "same", "completeness": "worse",
                                    "effectiveness": "worse"}
    assert change["verdict"] == "regressed"


def test_a_change_with_too_few_runs_is_measuring_only_while_it_can_still_fill(tmp_path):
    """The newest change is still collecting its runs; one the next change cut short never will."""
    runs = ([measured_run(i) for i in range(1, 6)] + [measured_run(i, recipe="c2") for i in range(6, 9)]
            + [measured_run(9, recipe="c3")])
    newest, _older = effects.changes(_home(tmp_path, runs))["routines"]["digest"]
    assert (newest["verdict"], newest["runs_after"]) == ("measuring", 1)
    runs = [*runs[:6], measured_run(7, recipe="c3"), measured_run(8, recipe="c3")]
    newest, cut_short = effects.changes(_home(tmp_path, runs))["routines"]["digest"]
    assert (cut_short["verdict"], cut_short["runs_after"]) == ("too few runs", 1)
    assert newest["verdict"] == "too few runs"           # its own before-side is that one run


def test_nothing_moving_past_its_noise_threshold_is_no_effect(tmp_path):
    """Ten percent more volume is under the signal's ratio."""
    runs = ([measured_run(i, volume=4_000_000) for i in range(1, 6)]
            + [measured_run(i, recipe="c2", volume=4_400_000) for i in range(6, 11)])
    (change,) = effects.changes(_home(tmp_path, runs))["routines"]["digest"]
    assert change["verdict"] == "no effect"


def test_a_release_is_judged_across_routines_and_never_cuts_a_routines_history(tmp_path):
    """A release is no change of the routine: it is judged over every routine that crossed it."""
    runs = []
    for slug in ("digest", "triage"):
        runs += [measured_run(i, slug=slug) for i in range(1, 6)]
        runs += [measured_run(i, slug=slug, engine="0.397.0", volume=2_000_000) for i in range(6, 11)]
    data = effects.changes(_home(tmp_path, runs, "digest", "triage"))
    assert data["routines"] == {"digest": [], "triage": []}     # a release is not a routine change
    (release,) = data["releases"]
    assert release["release"] == "0.397.0" and sorted(release["routines"]) == ["digest", "triage"]
    assert release["verdict"] == "improved" and release["volume_ratio"] == 0.5
    assert (release["confounded"], release["smeared"]) == (0, 0)


def test_model_and_rule_changes_roll_up_across_routines(tmp_path):
    """Changes that always moved together share one effect, so no row may claim the batch's as its
    own."""
    runs = []
    for slug in ("digest", "triage"):
        runs += [measured_run(i, slug=slug) for i in range(1, 4)]
        runs += [measured_run(i, slug=slug, model="Sonnet high", rules={"web-research": "r2"})
                 for i in range(4, 7)]
    fleet = effects.changes(_home(tmp_path, runs, "digest", "triage"))["fleet"]
    kinds = {(row["kind"], row["name"], row["from"], row["to"]) for row in fleet}
    assert kinds == {("model", "", "Opus high", "Sonnet high"),
                     ("model_id", "", "proxy/opus", "proxy/sonnet"),
                     ("rule", "web-research", "r1", "r2")}
    assert all(set(row["routines"]) == {"digest", "triage"} for row in fleet)
    # they changed TOGETHER at every run: no row may claim the batch's effect as its own
    assert all(row["alone"] == 0 and row["verdict"] == "too few runs" for row in fleet)
    assert all(row["together"]["runs_before"] == 6 for row in fleet)


def test_unfingerprinted_runs_conversations_and_children_are_not_measured(tmp_path):
    """Only a routine's own run that says what it ran on is evidence."""
    runs = [{**measured_run(1), "fingerprint": None}, {**measured_run(2), "depth": 1},
            measured_run(3, slug="c-20261008-120000")]
    data = effects.changes(_home(tmp_path, runs))
    assert data["routines"] == {} and data["measured_runs"] == 0


def test_model_fit_groups_runs_by_what_served_them(tmp_path):
    """Per catalog model, what the routine's runs met and cost."""
    runs = ([measured_run(i, volume=6_000_000) for i in range(1, 5)]
            + [measured_run(i, model="Sonnet high", volume=2_000_000, met=1)
               for i in range(5, 7)])
    fit = model_fit(_home(tmp_path, runs), "digest")
    assert [(g["model"], g["runs"]) for g in fit] == [("Opus high", 4), ("Sonnet high", 2)]
    assert fit[0]["met_rate"] == 1.0 and fit[1]["met_rate"] == 0.5
    assert fit[1]["volume"] == 2_000_000


def test_the_api_serves_the_fleet_and_one_routine(api_client):
    """The fleet's changes, one routine's with its model fit, and a 404 for a name nothing carries.
    """
    c, tmp = api_client
    _home(tmp, [measured_run(i) for i in range(1, 4)] + [measured_run(i, recipe="c2") for i in range(4, 7)])
    fleet = c.get("/api/changes").json()
    assert fleet["routines"][0]["routine"] == "digest" and fleet["measured_runs"] == 6
    one = c.get("/api/changes/digest").json()
    assert one["changes"][0]["verdict"] == "no effect" and one["model_fit"][0]["runs"] == 6
    assert c.get("/api/changes/nobody").status_code == 404


def test_a_rule_revised_alone_is_judged_on_every_holder_pooled(tmp_path):
    """Each holder ran once on either side — `too few runs` for each alone — and the pool of
    the three is judged; routines a hundred times apart in size weigh alike."""
    runs = []
    for slug, size in (("digest", 100_000_000), ("triage", 1_000_000), ("scan", 5_000_000)):
        runs += [measured_run(1, slug=slug, volume=size),
                 measured_run(2, slug=slug, volume=size * 3, rules={"web-research": "r2"})]
    data = effects.changes(_home(tmp_path, runs, "digest", "triage", "scan"))
    assert all(chs[0]["verdict"] == "too few runs" for chs in data["routines"].values())
    (row,) = data["fleet"]
    assert (row["alone"], row["runs_before"], row["runs_after"]) == (3, 3, 3)
    assert row["verdict"] == "regressed" and row["volume_ratio"] == 3.0
    assert row["together"] is None


def test_an_unknown_component_is_never_a_change(tmp_path):
    """A run rebuilt from history knows neither its catalog model nor its effort: a gap in the
    evidence, not a change in the routine."""
    rebuilt = []
    for i in range(1, 4):
        rec = measured_run(i, rebuilt=True)
        rec["fingerprint"] = {k: v for k, v in rec["fingerprint"].items() if k != "model"}
        rec["fingerprint"]["unknown"] = ["effort", "model"]
        rebuilt.append(rec)
    runs = [*rebuilt, *(measured_run(i) for i in range(4, 7))]
    data = effects.changes(_home(tmp_path, runs))
    assert data["routines"]["digest"] == []
    fit = model_fit(_home(tmp_path, runs), "digest")
    assert {(g["model"], g["model_id"], g["effort"], g["rebuilt"]) for g in fit} == {
        (None, "proxy/opus", None, 3), ("Opus high", "proxy/opus", "high", 0)}


def test_a_rebuilt_change_says_so(tmp_path):
    """A verdict over rebuilt runs is marked, since part of its evidence is unknown."""
    runs = ([measured_run(i, rebuilt=True) for i in range(1, 4)]
            + [measured_run(i, recipe="c2", rebuilt=True) for i in range(4, 7)])
    (change,) = effects.changes(_home(tmp_path, runs))["routines"]["digest"]
    assert change["reconstructed"] is True


def test_an_archived_routines_runs_count_for_the_fleet_and_not_for_its_successor(tmp_path):
    """A slug archived and created again is two routines: no change spans them, and the old one's
    runs are still evidence about the release they ran on."""
    runs = ([measured_run(i, volume=9_000_000) for i in range(1, 3)]
            + [measured_run(3, volume=3_000_000, engine="0.397.0")]
            + [measured_run(i, recipe="new") for i in range(5, 8)])
    home = _home(tmp_path, runs)
    old = home / ".archive" / "digest-20261004-000000"
    old.mkdir(parents=True)
    (old / "routine.yaml").write_text("slug: digest\n", encoding="utf-8")
    memo.reset()
    data = effects.changes(home)
    assert data["routines"] == {"digest": []}                  # no change across the two
    assert data["archived"] == ["digest-20261004-000000"]
    assert data["releases"][0]["routines"] == ["digest-20261004-000000"]
    assert data["measured_runs"] == 6


def test_the_fleet_week_by_week(tmp_path):
    """Each routine counts once a week; a cost reads against the routine's own median; a week
    without a run is kept, empty."""
    runs = [measured_run(1, volume=1_000_000), measured_run(2, volume=3_000_000, engine="0.397.0"),
            measured_run(1, slug="triage", volume=50_000_000), measured_run(15, slug="triage", volume=50_000_000)]
    weeks = effects.changes(_home(tmp_path, runs, "digest", "triage"))["timeline"]
    assert [w["week"] for w in weeks] == ["2026-W40", "2026-W41", "2026-W42"]
    first, empty, last = weeks
    assert (first["runs"], first["routines"]) == (3, 2)
    assert first["releases"] == ["0.396.0", "0.397.0"]
    assert first["signals"]["volume"] == 1.0          # digest: (0.5+1.5)/2 → median 1; triage 1
    assert empty["runs"] == 0 and empty["signals"]["volume"] is None
    assert last["models"] == {"proxy/opus": 1}


def test_the_api_serves_the_timelines(api_client):
    """The weekly line of the fleet and of one routine."""
    c, tmp = api_client
    _home(tmp, [measured_run(i) for i in range(1, 4)])
    fleet = c.get("/api/changes").json()
    assert fleet["timeline"][0]["runs"] == 3 and fleet["archived"] == []
    assert c.get("/api/changes/digest").json()["timeline"][0]["routines"] == 1


def test_a_release_a_routine_skipped_smears_the_one_it_moved_to(tmp_path):
    """A routine that jumped over a release crossed two at once, and both rows count it as smeared.
    """
    runs = [measured_run(i, engine=e) for i, e in ((1, "0.396.0"), (2, "0.396.0"), (3, "0.398.0"))]
    runs += [measured_run(i, slug="triage", engine=e)
             for i, e in ((1, "0.396.0"), (2, "0.397.0"), (3, "0.398.0"))]
    rel = {r["release"]: r for r in effects.changes(
        _home(tmp_path, runs, "digest", "triage"))["releases"]}
    assert sorted(rel) == ["0.397.0", "0.398.0"]
    assert rel["0.397.0"]["smeared"] == 1                      # its after-window ran 0.398
    assert rel["0.398.0"]["routines"] == ["digest", "triage"]
    assert rel["0.398.0"]["smeared"] == 1                      # digest: 0.397 between, median 1


def test_a_catalog_model_switch_counts_as_one_change_made_alone(tmp_path):
    """Name, provider id and effort move together when a routine switches its catalog model."""
    runs = []
    for slug in ("digest", "triage", "scan"):
        runs += [measured_run(1, slug=slug), measured_run(2, slug=slug, model="Sonnet low", effort="low")]
    fleet = effects.changes(_home(tmp_path, runs, "digest", "triage", "scan"))["fleet"]
    assert {r["kind"] for r in fleet} == {"model", "model_id", "effort"}
    assert all(r["alone"] == 3 and r["together"] is None for r in fleet)


def _digest(make_routine, *recipes: str) -> list[str]:
    """The routine `digest` with one commit per recipe; their commits."""
    d = make_routine(slug="digest")
    return [commit_recipe(d, text, message=f"recipe: {text}") for text in recipes]


def test_the_production_pages_one_line_names_the_newest_verdict_and_the_recipe_flag(
        api_client, make_routine):
    """The routine page carries one line about development: how many changes, the newest verdict,
    and the regression flag of the newest recipe change."""
    c, tmp = api_client
    v1, v2 = _digest(make_routine, "first", "sharpen the scan")
    write_usage_stream(tmp / "routines", [measured_run(i, recipe=v1) for i in range(1, 6)]
                       + [measured_run(i, recipe=v2, status="failed") for i in range(6, 11)])
    memo.reset()

    line = c.get("/api/changes/digest/summary").json()
    assert (line["changes"], line["latest"]) == (1, "regressed")
    assert line["at"].startswith("2026-10-06")
    assert line["recipe_regression"]["subject"] == "recipe: sharpen the scan"


def test_a_routine_with_nothing_measured_has_an_empty_line(api_client, make_routine):
    """Nulls rather than an error for a routine that exists, a 404 for one that does not."""
    c, _tmp = api_client
    make_routine(slug="quiet")
    memo.reset()
    assert c.get("/api/changes/quiet/summary").json() == {
        "routine": "quiet", "changes": 0, "latest": None, "at": None, "recipe_regression": None}
    assert c.get("/api/changes/nobody/summary").status_code == 404


def test_a_recipe_version_with_too_few_runs_is_not_evaluable_yet(api_client, make_routine):
    """An editor that re-edits before the previous edit has runs destroys its own evidence, so the
    answer is no and says how far off it is."""
    c, tmp = api_client
    v1, v2 = _digest(make_routine, "first", "sharpen the scan")
    write_usage_stream(tmp / "routines", [measured_run(i, recipe=v1) for i in range(1, 6)]
                       + [measured_run(i, recipe=v2) for i in range(6, 8)])
    memo.reset()

    reading = c.get("/api/changes/digest").json()["evaluable"]
    assert reading["recipe_commit"] == v2
    assert (reading["runs_on_recipe"], reading["min_runs"]) == (2, 3)
    assert reading["evaluable"] is False


def test_a_recipe_version_with_its_runs_in_is_evaluable(api_client, make_routine):
    """With enough runs of its own the change can be judged and the next edit has evidence behind
    it."""
    c, tmp = api_client
    v1, v2 = _digest(make_routine, "first", "sharpen the scan")
    write_usage_stream(tmp / "routines", [measured_run(i, recipe=v1) for i in range(1, 6)]
                       + [measured_run(i, recipe=v2) for i in range(6, 11)])
    memo.reset()

    reading = c.get("/api/changes/digest").json()["evaluable"]
    assert (reading["runs_on_recipe"], reading["evaluable"]) == (5, True)
    assert reading["newest_change"]["what"] == [
        {"kind": "recipe", "name": "", "from": v1, "to": v2}]


def test_a_model_switch_does_not_make_a_measured_recipe_read_as_unmeasured(api_client,
                                                                          make_routine):
    """A model switch opens a new window while the recipe stands unedited: runs are counted on the
    recipe, and the newest change's own count rides along so the confounder shows."""
    c, tmp = api_client
    (v1,) = _digest(make_routine, "first")
    write_usage_stream(tmp / "routines", [measured_run(i, recipe=v1) for i in range(1, 6)]
                       + [measured_run(6, recipe=v1, model="other-model")])
    memo.reset()

    reading = c.get("/api/changes/digest").json()["evaluable"]
    assert (reading["runs_on_recipe"], reading["evaluable"]) == (6, True)
    assert reading["newest_change"]["runs_after"] == 1          # the model window, not the recipe's
    assert reading["newest_change"]["what"][0]["kind"] == "model"
