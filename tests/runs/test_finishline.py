"""A routine's finish line: the outcomes that end it for good, who may call each one reached, and the
operator's page for editing it."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from rsched.messages import pending
from rsched.runs import finishline
from run_builders import mk_run

DAY = dt.date(2026, 9, 29)


def _line(tmp_path, outcomes, until=""):
    return finishline.save(tmp_path, {"outcomes": outcomes, "until": until}, now="t")


def test_save_assigns_stable_ids_and_keeps_existing_ones(tmp_path):
    """Runs answer for an outcome by its id, so an edit never renumbers one."""
    doc = _line(tmp_path, [{"text": "submitted", "judge": "run"},
                           {"id": "g4", "text": "funded"},
                           {"text": "  "}])
    assert [o["id"] for o in doc["outcomes"]] == ["g1", "g4"]      # a blank outcome is dropped
    assert doc["outcomes"][1]["judge"] == "you"                    # the default judge
    again = _line(tmp_path, [*doc["outcomes"], {"text": "reported"}])
    assert [o["id"] for o in again["outcomes"]] == ["g1", "g4", "g2"]


@pytest.mark.parametrize("content", [None, "{not json"])
def test_a_missing_or_corrupt_file_is_the_empty_finish_line(tmp_path, content):
    """Empty means the routine runs until it is switched off."""
    if content is not None:
        finishline.path(tmp_path).parent.mkdir(parents=True)
        finishline.path(tmp_path).write_text(content, encoding="utf-8")
    doc = finishline.load(tmp_path)
    assert doc == {"outcomes": [], "until": ""}
    assert finishline.reached(doc, DAY) == ""
    assert not finishline.goal_reached(tmp_path, DAY)


def test_a_date_outcome_keeps_its_date_and_no_other_judge_does():
    doc = finishline.normalize({"outcomes": [
        {"text": "deadline", "judge": "date", "date": "2026-10-01"},
        {"text": "x", "judge": "run", "date": "2026-10-01"},
        {"text": "y", "judge": "date", "date": "soon"}]})
    assert [o["date"] for o in doc["outcomes"]] == ["2026-10-01", "", ""]
    assert finishline.problems(doc) == ["y: a date outcome needs its date (YYYY-MM-DD)"]


def test_an_impossible_calendar_date_is_no_date_at_all():
    """`2026-02-30` has the YYYY-MM-DD shape and names no day. Kept, it would make every later
    question to the calendar raise, inside the scan that lists every routine.
    """
    doc = finishline.normalize({
        "outcomes": [{"text": "x", "judge": "date", "date": "2026-02-30"}],
        "until": "2026-13-01"})
    assert doc["outcomes"][0]["date"] == "" and doc["until"] == ""
    assert finishline.problems(doc) == ["x: a date outcome needs its date (YYYY-MM-DD)"]
    assert finishline.reached(doc, DAY) == ""


def test_a_hand_written_file_with_a_bad_date_or_no_ids_still_reads(tmp_path):
    """The operator can edit the file by hand. An outcome with no id gets one, because a run
    owes an entry per open outcome and can only name a `g<n>`.
    """
    finishline.path(tmp_path).parent.mkdir(parents=True)
    finishline.path(tmp_path).write_text(json.dumps({
        "outcomes": [{"text": "closes", "judge": "date", "date": "2026-02-30"},
                     {"text": "approved", "judge": "you"}],
        "until": "2026-02-31"}), encoding="utf-8")
    doc = finishline.load(tmp_path)
    assert [o["id"] for o in doc["outcomes"]] == ["g1", "g2"]
    assert finishline.goal_reached(tmp_path, DAY) is False
    assert [o["id"] for o in finishline.open_outcomes(doc)] == ["g2"]


@pytest.mark.parametrize(("line", "expected"), [
    ("run: the PDF is submitted", ("run", "the PDF is submitted", "")),
    ("you: Alex is happy with it", ("you", "Alex is happy with it", "")),
    ("2026-10-15: the call closes", ("date", "the call closes", "2026-10-15")),
    ("whatever the person said", ("you", "whatever the person said", "")),
])
def test_a_line_in_words_names_its_judge(line, expected):
    """A line in no known form keeps the person's words, as an outcome only they can judge."""
    (outcome,) = finishline.from_words([line])["outcomes"]
    assert (outcome["judge"], outcome["text"], outcome["date"]) == expected


def test_an_until_line_is_no_outcome():
    doc = finishline.from_words(["run: submitted", "until 2026-12-31"])
    assert doc["until"] == "2026-12-31" and len(doc["outcomes"]) == 1


def test_until_ends_the_routine_whatever_the_outcomes_say(tmp_path):
    """The day itself still runs."""
    _line(tmp_path, [{"text": "submitted", "judge": "run"}], until="2026-09-28")
    assert finishline.reached(finishline.load(tmp_path), DAY) == \
        "its end date 2026-09-28 has passed"
    assert finishline.reached(finishline.load(tmp_path), dt.date(2026, 9, 28)) == ""


def test_every_outcome_must_be_reached(tmp_path):
    _line(tmp_path, [{"text": "a", "judge": "date", "date": "2026-09-01"},
                     {"text": "b", "judge": "you"}])
    assert finishline.reached(finishline.load(tmp_path), DAY) == ""
    _line(tmp_path, [{"id": "g1", "text": "a", "judge": "date", "date": "2026-09-01"},
                     {"id": "g2", "text": "b", "judge": "you", "status": "met"}])
    assert finishline.reached(finishline.load(tmp_path), DAY) == \
        "every outcome of its finish line is reached"


def test_a_run_only_lands_met_on_an_outcome_it_judges(tmp_path):
    """The operator's outcomes and the calendar's stay open, whatever a run claims."""
    _line(tmp_path, [{"text": "a", "judge": "run"}, {"text": "b", "judge": "you"},
                     {"text": "c", "judge": "date", "date": "2027-01-01"}])
    newly = finishline.record(tmp_path, {"g1": ("met", "the portal says received"),
                                         "g2": ("met", "I think so"),
                                         "g3": ("met", "sure")}, run_id="r:1", now="t")
    assert newly == ["g1"]
    rows = {o["id"]: o for o in finishline.load(tmp_path)["outcomes"]}
    assert rows["g1"]["status"] == "met" and rows["g1"]["evidence"] == "the portal says received"
    assert rows["g1"]["met_run"] == "r:1"
    assert rows["g2"]["status"] == "open" and rows["g3"]["status"] == "open"


def test_a_distance_is_kept_per_outcome_for_the_next_reader(tmp_path):
    _line(tmp_path, [{"text": "b", "judge": "you"}])
    finishline.record(tmp_path, {"g1": ("distance", "two sections left")}, run_id="r:2",
                      now="t2")
    row = finishline.load(tmp_path)["outcomes"][0]
    assert (row["distance"], row["distance_run"], row["distance_ts"]) == \
        ("two sections left", "r:2", "t2")


def test_a_met_outcome_stays_met_until_the_operator_reopens_it(tmp_path):
    _line(tmp_path, [{"text": "a", "judge": "run"}])
    finishline.record(tmp_path, {"g1": ("met", "done")}, run_id="r:1", now="t")
    finishline.record(tmp_path, {"g1": ("distance", "hm")}, run_id="r:2", now="t")
    assert finishline.load(tmp_path)["outcomes"][0]["status"] == "met"
    assert finishline.reopen(tmp_path) == ["g1"]
    row = finishline.load(tmp_path)["outcomes"][0]
    assert row["status"] == "open" and row["evidence"] == "done"      # the evidence is kept


def test_an_operator_save_never_erases_what_a_run_reported(tmp_path):
    """And never invents it: the reported fields are the engine's, whatever the page sends."""
    _line(tmp_path, [{"text": "b", "judge": "you"}])
    finishline.record(tmp_path, {"g1": ("distance", "one step left")}, run_id="r:1", now="t",
                      disputes={"g1": "unused"})
    _line(tmp_path, [{"id": "g1", "text": "b, reworded", "judge": "you",
                      "distance": "forged", "evidence": "forged"}])
    row = finishline.load(tmp_path)["outcomes"][0]
    assert row["text"] == "b, reworded" and row["distance"] == "one step left"
    assert row["evidence"] == ""


def test_the_operators_own_tick_is_stamped(tmp_path):
    doc = finishline.save(tmp_path, {"outcomes": [{"text": "b", "judge": "you",
                                                   "status": "met"}]}, now="2026-09-29T10:00")
    assert doc["outcomes"][0]["met_ts"] == "2026-09-29T10:00"


def test_a_disputed_met_keeps_the_objection(tmp_path):
    """The model keeps the last word; the engine keeps the disagreement for the operator."""
    _line(tmp_path, [{"text": "a", "judge": "run"}])
    finishline.record(tmp_path, {"g1": ("met", "I did")}, run_id="r:1", now="t",
                      disputes={"g1": "no action opened the file"})
    row = finishline.load(tmp_path)["outcomes"][0]
    assert row["status"] == "met" and row["disputed"] == "no action opened the file"


# ---- the operator's page ---------------------------------------------------------------------

def test_the_page_saves_a_finish_line_and_reads_it_back(api_client, make_routine):
    """Beside it stand what one run owes, the recipe's Done-when lines."""
    c, _ = api_client
    d = make_routine(slug="fl")
    (d / "main.md").write_text("# R\n\n## Done when\n\n- d1 — read back\n", encoding="utf-8")
    url = "/api/routines/fl/finish-line"
    empty = c.get(url).json()
    assert (empty["outcomes"], empty["until"], empty["reached"]) == ([], "", "")
    assert [line["id"] for line in empty["done_when"]] == ["d1"]
    saved = c.put(url, json={"outcomes": [{"text": "submitted", "judge": "run"}],
                             "until": "2027-01-31"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["live_run"] is False
    for body in (saved.json(), c.get(url).json()):
        assert body["outcomes"][0]["id"] == "g1" and body["until"] == "2027-01-31"


def test_the_page_shows_the_verdicts_the_last_runs_gave(api_client, make_routine):
    c, _ = api_client
    ts = "20260928-100000"
    run_dir = mk_run(make_routine(slug="fl"), ts, "finished")
    (run_dir / "status.json").write_text(json.dumps({"accounting": ["d1 met: read back"]}),
                                         encoding="utf-8")
    assert c.get("/api/routines/fl/finish-line").json()["verdicts"] == [
        {"run": ts, "accounting": {"d1": ["met", "read back"]}}]


@pytest.mark.parametrize(("body", "status"), [
    ({"until": "next week"}, 400),
    ({"until": "2026-02-30"}, 400),
    ({"outcomes": [{"text": "x", "judge": "robot"}]}, 400),
    ({"outcomes": [{"text": "x", "judge": "date"}]}, 400),
    ({"outcomes": [{"text": "x", "judge": "date", "date": "2026-02-30"}]}, 400),
    ({"outcomes": [{"text": "x", "distance": "forged"}]}, 422),     # the engine's field
    ({"goal": "x"}, 422),
])
def test_a_finish_line_the_page_cannot_keep_is_refused(api_client, make_routine, body, status):
    c, _ = api_client
    make_routine(slug="fl")
    assert c.put("/api/routines/fl/finish-line", json=body).status_code == status


def test_a_save_that_completes_the_line_queues_the_retirement_card(api_client, make_routine):
    c, tmp = api_client
    make_routine(slug="fl")
    c.put("/api/routines/fl/finish-line", json={
        "outcomes": [{"text": "approved", "judge": "you", "status": "met"}]})
    queued = pending.load_all(tmp / "routines")
    assert [(q["kind"], q["routine"]) for q in queued] == [("goal-reached", "fl")]
