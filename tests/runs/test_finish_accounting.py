"""What a run owes at its finish and how it answers: the recipe's Done-when lines or the goals a
person set, plus the open outcomes of the finish line, each with a verdict."""

from __future__ import annotations

import json

import pytest

from rsched.engine.finish import accounting
from rsched.engine.goals import goals
from rsched.engine.prompt import finish_digest
from rsched.library import donewhen
from rsched.runs import brief, finishline
from run_builders import mk_run

RECIPE = """# Recipe

## Run flow

1. gather, then publish.

## Done when

- d1 · gather — every due source was read, or recorded as unreadable
- d2 · publish — the page is published and read back
- d3 — the ledger records what was decided and why

## Never

- publish unverified numbers
"""


def test_done_when_reads_ids_stages_and_text():
    assert donewhen.parse(RECIPE) == [
        {"id": "d1", "stage": "gather",
         "text": "every due source was read, or recorded as unreadable"},
        {"id": "d2", "stage": "publish", "text": "the page is published and read back"},
        {"id": "d3", "stage": "", "text": "the ledger records what was decided and why"}]


def test_a_recipe_without_the_section_owes_nothing():
    recipe = "# Recipe\n\nDo it.\n"
    assert donewhen.parse(recipe) == [] and donewhen.problems(recipe) == []


def test_done_when_problems_name_format_ids_and_stages():
    bad = RECIPE.replace("- d2 · publish", "- d4 · pubish").replace("- d3 —", "* d3 —")
    found = donewhen.problems(bad, {"gather", "publish"})
    assert any("is not `- d<n>" in p for p in found)
    assert "Done when d4: no stage module stages/pubish.md" in found
    assert "Done when: ids run d1, d2, … in order with no gaps" in found
    assert donewhen.problems(RECIPE, {"gather", "publish"}) == []


def test_an_empty_section_is_a_problem():
    assert "Done when: the section lists no outcome" in donewhen.problems(
        "# R\n\n## Done when\n\n## Never\n\n- x\n")


# ---- the verdicts ----------------------------------------------------------------------------

DONE = [{"id": "d1", "stage": "", "text": "a"}, {"id": "d2", "stage": "", "text": "b"}]
OUTCOMES = [{"id": "g1", "judge": "run", "text": "x"}, {"id": "g2", "judge": "you", "text": "y"}]
SOUND = {"absent": [], "missing": [], "bare": [], "placeholder": [], "refused": []}


def _problems(entries: list[str], outcomes=OUTCOMES) -> dict:
    return accounting.problems(accounting.parse(entries), DONE, outcomes)


def test_parse_reads_the_four_verdicts():
    got = accounting.parse(["d1 met: the page reads back", "D2 not due: nothing new since r:4",
                            "g1 distance: two left", "garbage", "g2 unmet: x"])
    assert got == {"d1": ("met", "the page reads back"),
                   "d2": ("not due", "nothing new since r:4"),
                   "g1": ("distance", "two left"), "g2": ("unmet", "x")}
    assert accounting.parse("d1 met: x") == {}       # a string is not the field


def test_a_complete_accounting_has_no_problems():
    assert _problems(["d1 met: the ledger matches", "d2 unmet: waits on Kai",
                      "g1 met: portal receipt", "g2 distance: the review"]) == SOUND


def test_missing_and_bare_entries_are_named():
    found = _problems(["d1 met:", "g1 distance: soon"])
    assert found["missing"] == ["d2", "g2"] and found["bare"] == ["d1"]


def test_an_outcome_takes_only_the_verdicts_its_judge_allows():
    """A run may never claim what the operator judges, and an outcome is never merely unmet: what
    remains of it is its distance."""
    refused = _problems(["d1 met: a", "d2 met: b", "g1 unmet: x", "g2 met: done"])["refused"]
    assert refused == [
        "g1: an outcome of the finish line takes `distance` or, when the run proves it, `met`",
        "g2: only the operator judges this outcome — report its distance"]


def test_a_done_when_line_takes_no_distance():
    assert _problems(["d1 distance: far", "d2 met: b"], [])["refused"] == [
        "d1: a Done-when line or a goal is met, unmet or not due"]


def test_the_deferral_says_what_is_missing_and_the_shape():
    msg = accounting.deferral({**SOUND, "missing": ["d2"], "bare": ["d1"]})
    assert msg.startswith("OBSERVATION (finish deferred): your `accounting` is incomplete")
    assert "no entry for d2" in msg and "nothing after the verdict for d1" in msg
    assert "`g<n> distance: <what remains>`" in msg


def test_unmet_residuals_carry_the_runs_own_words():
    assert accounting.unmet_residuals(["d1 met: ok", "d2 unmet: Kai has not answered"]) == \
        ["d2 — Kai has not answered"]


# ---- what the next run is told ---------------------------------------------------------------

@pytest.fixture
def routine(tmp_path):
    (tmp_path / "main.md").write_text(RECIPE, encoding="utf-8")
    return tmp_path


def test_a_routine_owing_nothing_reads_only_the_recipe_ask(tmp_path):
    (tmp_path / "main.md").write_text("# R\n\nDo it.\n", encoding="utf-8")
    assert finish_digest.digest_section(tmp_path).startswith("RECIPE REVISIONS:")


def test_the_digest_states_the_finish_line_and_what_is_owed(routine):
    finishline.save(routine, {"outcomes": [
        {"text": "submitted", "judge": "run"},
        {"text": "approved", "judge": "you", "status": "met"},
        {"text": "closes", "judge": "date", "date": "2026-10-15"}], "until": "2026-12-31"}, now="t")
    finishline.record(routine, {"g1": ("distance", "the budget table")}, run_id="r:1", now="t")
    text = finish_digest.digest_section(routine)
    assert "FINISH LINE (the operator's" in text
    assert "○ [g1] submitted — the run proves it · last distance: the budget table" in text
    assert "✓ [g2] approved — the operator decides" in text
    assert "○ [g3] closes — on its date 2026-10-15" in text
    assert "The routine stops after 2026-12-31 whatever else is reached." in text
    assert "one entry per line of your recipe's `## Done when`" in text
    assert "one per open finish-line outcome" in text


def test_the_digest_carries_what_the_last_run_left_unmet(routine):
    """The last run's only: what an earlier one left, the last one has answered for since."""
    for ts, entries in (("20260927-100000", ["d1 unmet: old news"]),
                        ("20260928-100000", ["d1 met: x", "d2 unmet: the host was down"])):
        run_dir = mk_run(routine, ts, "finished")
        (run_dir / "status.json").write_text(json.dumps({"accounting": entries}), encoding="utf-8")
    text = finish_digest.digest_section(routine)
    assert "THE LAST RUN LEFT UNMET" in text
    assert "d2 — the host was down" in text and "old news" not in text


# ---- a brief ---------------------------------------------------------------------------------

def test_a_brief_stands_in_for_the_done_when_list(routine):
    """It is the run's first goal, so a briefed run answers for its goals and not for the recipe's
    lines, in the same three verdicts."""
    ledger = goals.seed("re-check the Q3 figures only")
    text = finish_digest.digest_section(routine, goals=ledger)
    assert "GOALS (what a person asked of this routine" in text
    assert "[b1] re-check the Q3 figures only" in text
    assert "`b<n> met: <evidence>` or `b<n> unmet: <what remains>`" in text
    assert "one entry per line of your recipe" not in text
    owed = goals.owed(ledger)
    assert accounting.problems(accounting.parse(["b1 met: they match"]), owed, []) == SOUND
    assert accounting.problems(accounting.parse(["b1 distance: far"]), owed, [])["refused"] == [
        "b1: a Done-when line or a goal is met, unmet or not due"]


def test_a_brief_round_trips_through_the_run_dir(tmp_path):
    brief.write(tmp_path, "  re-check\n the   figures  ")
    assert brief.read(tmp_path) == "re-check the figures"
    assert brief.read(tmp_path / "nowhere") == ""


def test_run_now_hands_its_brief_to_the_runner(api_client, make_routine):
    c, _ = api_client
    make_routine(slug="briefed")
    runner = c.app.state.runner
    fired = []

    async def fire(cfg, *, reason="schedule", brief=""):
        fired.append((cfg.slug, reason, brief))
        return f"{cfg.slug}:1"

    runner.fire = fire
    assert c.post("/api/routines/briefed/run", json={"brief": "only the Q3 figures"}) \
        .status_code == 200
    assert c.post("/api/routines/briefed/run").status_code == 200
    assert fired == [("briefed", "manual", "only the Q3 figures"), ("briefed", "manual", "")]
    assert c.post("/api/routines/briefed/run", json={"brief": "x" * 301}).status_code == 422
