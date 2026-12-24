"""A HELD answer (`answerfile.HELD`) waits for the operator: no run reads it, no gate counts it,
its card says why no run will, and only `deliver` releases it."""

from datetime import UTC, datetime

import pytest
import yaml

from rsched.core.paths import atomic_write_json
from rsched.messages import answerfile
from rsched.messages.inbox_questions import collect_deferred_answers, open_questions, take_answer
from rsched.scheduling.gates.gate_builtin import pending_answers
from servers import authed_client, make_test_server

WHY = "a recipe-revision leg took this answer on 2026-12-09 and no run ever read it"


def _held(d, qid="q-h1"):
    atomic_write_json(d / "questions" / "pending" / f"{qid}.json",
                      {"qid": qid, "question": "Build it?", "options": [], "asked": "20261209",
                       "mode": "deferred"})
    answerfile.write(d, qid, {"text": "build it", "source": "web", answerfile.HELD: WHY})


def test_no_run_consumes_a_held_answer_and_no_gate_counts_it(make_routine, tmp_path):
    d = make_routine(slug="held")
    _held(d)
    consumed = tmp_path / "consumed"
    assert collect_deferred_answers(d, consumed) == []
    assert take_answer(d, "q-h1", consumed) is None
    assert answerfile.path(d, "q-h1").is_file()
    assert pending_answers(d) is False
    [row] = open_questions(d)
    assert row["answered"] is True and row["held"] == WHY


def test_a_released_answer_is_read_by_the_next_run(make_routine, tmp_path):
    d = make_routine(slug="held")
    _held(d)
    assert answerfile.release(d, "q-h1") is True
    assert pending_answers(d) is True
    [pair] = collect_deferred_answers(d, tmp_path / "consumed")
    assert pair["answer"] == "build it"


@pytest.fixture
def client(tmp_path, make_routine):
    d = make_routine(slug="apih")            # it HAS a clock: only the hold makes it undelivered
    with authed_client(make_test_server(tmp_path)) as c:
        c.app.state.scheduler.next_fires["apih"] = datetime(2026, 12, 20, tzinfo=UTC)
        yield c, d


def test_the_card_says_why_and_deliver_releases_it_for_the_run_it_starts(client):
    c, d = client
    _held(d)
    row = next(q for q in c.get("/api/questions").json()["items"] if q["qid"] == "q-h1")
    assert row["pickup"] == {"state": "never", "why": WHY}
    seen = []

    async def fire(cfg, *, reason="schedule", brief=""):
        seen.append(answerfile.held(answerfile.read(d, "q-h1")))
        return "apih:20261219-170000"

    c.app.state.runner.fire = fire
    r = c.post("/api/questions/q-h1/deliver")
    assert r.status_code == 200, r.text
    assert seen == [""]                      # released BEFORE the run's boot reads the inbox


def test_a_deliver_that_starts_no_run_keeps_the_hold(client):
    c, d = client
    _held(d)

    async def refuse(cfg, *, reason="schedule", brief=""):
        return None

    c.app.state.runner.fire = refuse
    assert c.post("/api/questions/q-h1/deliver").status_code == 409
    assert answerfile.held(answerfile.read(d, "q-h1")) == WHY


def test_settle_archives_a_held_answer_without_a_run(client):
    c, d = client
    _held(d)
    assert c.post("/api/questions/q-h1/settle").status_code == 200
    assert not answerfile.path(d, "q-h1").exists()
    cfg = yaml.safe_load((d / "routine.yaml").read_text())
    assert cfg["slug"] == "apih"
