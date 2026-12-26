"""Several questions in one `ask_user`: one record each under one batch id, never blocking, each
with the class its subject gives it."""


import jsonschema
import pytest

from ask_loops import ask_loop, pending_records
from helpers import run_context
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import validate_action
from rsched.engine.asks import batch
from rsched.engine.asks.protocol import handle_ask

TS = "20260708-070000"


# ---- one action, one dispatch, N records --------------------------------------------------

def test_a_batch_files_one_record_per_question_sharing_a_batch_id(make_routine):
    d = make_routine(slug="batchask")
    ctx = run_context(d, TS, turn=7)

    obs = batch.handle(ask_loop(ctx), {
        "kind": "ask_user",
        "questions": [
            {"question": "Which folder do the invoices live in?", "options": ["a", "b"]},
            {"question": "Keep the Tuesday slot?", "default": "keep it"},
            {"question": "May I read the project folder?", "request": "fs-read:~/project"},
        ]}, poll_s=0.01)

    assert obs["kind"] == "ask_user"
    assert obs["count"] == 3
    rows = pending_records(d)
    assert len(rows) == 3, "one record per question — the Decisions page renders one card each"
    assert len({r["qid"] for r in rows}) == 3, "each record keeps its own qid"
    batches = {r["batch"] for r in rows}
    assert len(batches) == 1, f"every record shares ONE batch id, got {batches}"
    assert obs["batch"] == rows[0]["batch"]
    # the run is told which record each question became, so it can refer to them later —
    # in the order it ASKED them (the pending dir's filenames sort `-7.json` after `-7-2.json`)
    assert {f["qid"] for f in obs["filed"]} == {r["qid"] for r in rows}
    assert [f["question"] for f in obs["filed"]] == [
        "Which folder do the invoices live in?", "Keep the Tuesday slot?",
        "May I read the project folder?"]


def test_a_batch_never_blocks_the_process(make_routine):
    """Answers come hours later if at all, so the records are filed as deferred and the run carries
    on."""
    d = make_routine(slug="batchdefer")
    ctx = run_context(d, TS, turn=2)

    obs = batch.handle(ask_loop(ctx), {
        "kind": "ask_user",
        "questions": [{"question": "One?"}, {"question": "Two?"}]}, poll_s=0.01)

    assert obs["mode"] == "deferred"
    assert all(r["mode"] == "deferred" for r in pending_records(d))


# ---- the class: subject decides the default, the run may override ------------------------

def test_the_subject_sets_the_default_class(make_routine):
    d = make_routine(slug="batchclass")
    ctx = run_context(d, TS, turn=3)

    batch.handle(ask_loop(ctx), {
        "kind": "ask_user",
        "questions": [
            {"question": "Which wording do you prefer?"},
            {"question": "May I use the Discord bot?", "request": "util:discord"},
        ]}, poll_s=0.01)

    by_q = {r["question"]: r for r in pending_records(d)}
    assert by_q["Which wording do you prefer?"]["class"] == "closing"
    assert by_q["May I use the Discord bot?"]["class"] == "blocking"


def test_the_run_may_override_one_question_to_blocking(make_routine):
    d = make_routine(slug="batchoverride")
    ctx = run_context(d, TS, turn=4)

    batch.handle(ask_loop(ctx), {
        "kind": "ask_user",
        "questions": [
            {"question": "Which of the two tones?"},
            {"question": "Which account do I bill this to?", "blocks_work": True},
        ]}, poll_s=0.01)

    by_q = {r["question"]: r for r in pending_records(d)}
    assert by_q["Which of the two tones?"]["class"] == "closing"
    assert by_q["Which account do I bill this to?"]["class"] == "blocking", (
        "the run's own override: without this answer it cannot do the work it was fired to do")


def test_a_single_question_ask_is_unchanged_but_for_its_class(make_routine):
    """The dominant live path: same observation, same record keys, plus the class fact."""
    d = make_routine(slug="singleask")
    ctx = run_context(d, TS, turn=11)

    obs = handle_ask(ask_loop(ctx), {"kind": "ask_user", "question": "Which city?",
                                  "mode": "deferred"}, poll_s=0.01)

    assert obs == {"kind": "ask_user", "qid": obs["qid"], "mode": "deferred"}
    (record,) = pending_records(d)
    assert set(record) == {"qid", "question", "options", "asked", "mode", "type", "class"}
    assert record["class"] == "closing"
    assert "batch" not in record, "a lone ask was not asked together with anything"


def test_a_single_question_ask_may_claim_blocking_too(make_routine):
    d = make_routine(slug="singleblocks")
    ctx = run_context(d, TS, turn=12)

    handle_ask(ask_loop(ctx), {"kind": "ask_user", "question": "Which API key should I use?",
                            "mode": "deferred", "blocks_work": True}, poll_s=0.01)

    (record,) = pending_records(d)
    assert record["class"] == "blocking"


# ---- the schema declares the fields, so the applier can see them -------------------------

def test_the_schema_carries_the_batch_fields(make_routine):
    """`ACTION_SCHEMA` is additionalProperties: false — an undeclared sub-field is stripped
    silently, with no error and no log line, and the applier never sees it.
    """
    action = {"say": "two questions", "kind": "ask_user",
              "questions": [{"question": "One? I recommend a — b costs a rerun.",
                             "options": ["a", "b"], "default": "a",
                             "blocks_work": True},
                            {"question": "Two?", "request": "secret:FOO_KEY",
                             "config_patch": {"budgets": {"max_turns": 100}}}],
              "blocks_work": False}
    jsonschema.Draft202012Validator(ACTION_SCHEMA).validate(action)
    assert validate_action(action) == []


def test_a_batch_has_a_brief_and_an_observation_that_say_it_is_several():
    """A batch carries no `question`, the field an `ask_user` is briefed by, so its turn record,
    digest and reminder match name the first question and how many follow."""
    from rsched.engine.actions.canon import brief_value
    from rsched.engine.observations.asks import ask_user

    action = {"say": "s", "kind": "ask_user",
              "questions": [{"question": "Which folder?"}, {"question": "Which account?"}]}
    assert brief_value(action) == "Which folder? (+1 more)"

    line = ask_user({"kind": "ask_user", "batch": "qb-20260708-070000-3", "mode": "deferred",
                         "count": 3, "blocking": 1, "filed": []})
    assert "3 questions filed as one batch" in line
    assert "1 marked blocking" in line
    assert "filed as deferred" not in line, "a batch is N records, not one"


def test_the_count_is_the_records_that_exist(make_routine):
    """A question refused at filing leaves `count` at the number of records that exist, and the
    observation carries the refusal beside it."""
    d = make_routine(slug="batchcount")
    ctx = run_context(d, TS, turn=9)

    obs = batch.handle(ask_loop(ctx), {
        "kind": "ask_user",
        "questions": [
            {"question": "Which folder do the invoices live in?"},
            {"question": "Add the rule?", "config_patch": {"settings": {"rules": ["a"]}}},
        ]}, poll_s=0.01)

    assert len(pending_records(d)) == 1, "the refused question filed no record"
    assert obs["count"] == 1, f"count must be what reached his page, got {obs['count']}"
    assert len(obs["filed"]) == 2, "the run still sees what happened to each question"
    assert len(obs["refused"]) == 1
    assert "settings" in obs["refused"][0]["error"]
    assert "REFUSED" in obs["refused_note"]


def test_a_refused_question_is_not_counted_as_filed():
    """The rendered line says how many were filed, that one was REFUSED so nobody was asked, and
    why: a run that reads it as filed waits for an answer nobody was asked for (F893)."""
    from rsched.engine.observations.asks import ask_user

    obs = {"kind": "ask_user", "batch": "qb-20260708-070000-3", "mode": "deferred",
           "count": 1, "blocking": 0, "filed": [],
           "refused": [{"question": "Which rules?", "error": "config_patch key(s) 'settings'"}],
           "refused_note": " 1 REFUSED, so it is on NO surface of his and nobody was asked — "
                           "re-file this turn: config_patch key(s) 'settings'"}
    line = ask_user(obs)
    assert "1 questions filed as one batch" in line
    assert "REFUSED" in line, "a refusal the run cannot see is a question nobody answers"
    assert "nobody was asked" in line
    assert "config_patch key(s) 'settings'" in line, "the reason must be actionable in place"


@pytest.mark.parametrize(("action", "needle"), [
    ({"say": "s", "kind": "ask_user"}, "question"),
    ({"say": "s", "kind": "ask_user", "question": "a?",
      "questions": [{"question": "b?"}]}, "not both"),
    ({"say": "s", "kind": "ask_user", "mode": "blocking",
      "questions": [{"question": "b?"}]}, "batch"),
    ({"say": "s", "kind": "ask_user", "questions": []}, "1-"),
    ({"say": "s", "kind": "ask_user", "questions": [{"question": "  "}]}, "question"),
    ({"say": "s", "kind": "ask_user",
      "questions": [{"question": "b?", "options": ["a", "b", "c", "d", "e", "f"]}]}, "options"),
])
def test_the_grammar_refuses_an_incoherent_batch(action, needle):
    problems = validate_action(action)
    assert problems, f"expected a refusal naming {needle!r}"
    assert any(needle in p for p in problems), problems
