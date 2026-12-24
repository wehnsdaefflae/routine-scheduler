"""The judge eval set (D259 item 2): a past judge objection rebuilt as a case, the person's label
on it, a judge model's score against those labels, the console's read and label routes, and the
`rsched validate` note that names a judge model which has not passed."""

from __future__ import annotations

import json
from types import SimpleNamespace

from tests.helpers import server_config

from rsched.cli.cli_judgeevals import collect
from rsched.cli.verifier_model import unscored_judge_problem
from rsched.endpoints.base import Completion
from rsched.engine.finish import judgecases, verifier
from rsched.measures import judgeevals

OBJECTION = {"id": "d1", "text": "the report is written", "evidence": "no write_file reached it"}


def _run_events(*, structured: bool = True, sensor: bool = False) -> list[dict]:
    deferral = {"kind": "finish", "rejected": True, "claims_unsupported": ["d1"],
                "message": verifier.challenge_message([OBJECTION])}
    if structured:
        deferral["objections"] = [OBJECTION]
    if sensor:
        deferral["checks_failed"] = True
    return [
        {"type": "assistant_action", "turn": 1, "payload": {"kind": "util", "name": "notes", "args": []}},
        {"type": "observation", "turn": 1, "payload": {"kind": "util", "name": "notes", "exit": 0, "stdout": "notes", "stderr": ""}},
        {"type": "assistant_action", "turn": 2,
         "payload": {"kind": "finish", "status": "ok", "summary": "wrote the report"}},
        {"type": "observation", "turn": 2, "payload": deferral},
        {"type": "assistant_action", "turn": 3,
         "payload": {"kind": "finish", "status": "ok", "summary": "wrote it, turn 1"}},
        {"type": "stopping_update", "payload": {"judged": {"d1": "met"}, "disputed": ["d1"]}},
    ]


def test_an_objection_becomes_one_case_with_the_judges_inputs_and_what_came_next():
    """One judge deferral is one case per objected claim: the claim, the objection, the
    finish summary and the conversation as it stood, plus the run's answer afterwards."""
    [case] = judgecases.from_events("r:20261201-000000", _run_events())
    assert case["id"] == "r:20261201-000000#2#d1"
    assert case["claim"] == {"id": "d1", "text": OBJECTION["text"]}
    assert case["objection"] == OBJECTION["evidence"]
    assert case["summary"] == "wrote the report"
    assert "notes" in case["tail"]
    assert case["after"] == {"verdict": "met", "disputed": True}


def test_a_deferral_without_a_structured_record_is_read_off_the_engines_own_message():
    """An archived deferral carries only its message; `challenge_message`'s own output parses
    back into the same objection, and a sensor deferral is no judge call at all."""
    [case] = judgecases.from_events("r:1", _run_events(structured=False))
    assert case["objection"] == OBJECTION["evidence"]
    assert judgecases.from_events("r:1", _run_events(sensor=True)) == []


def test_cases_dedupe_and_the_newest_label_is_the_label(tmp_path):
    """Collecting twice adds nothing twice; a label is a later row, and an unknown case or
    label is refused."""
    cases = judgecases.from_events("r:1", _run_events())
    assert judgeevals.add_cases(tmp_path, cases) == 1
    assert judgeevals.add_cases(tmp_path, cases) == 0
    cid = cases[0]["id"]
    judgeevals.label(tmp_path, cid, "judge")
    judgeevals.label(tmp_path, cid, "run", "the turn-1 read shows it")
    assert judgeevals.labels(tmp_path)[cid]["label"] == "run"
    for bad in (("nope", "judge"), (cid, "maybe")):
        try:
            judgeevals.label(tmp_path, *bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad} was accepted")


def test_a_score_passes_only_over_enough_decisive_labels():
    """A `judge` label wants the claim refuted, `run` wants it supported, `unclear` counts
    nowhere; fewer than MIN_LABELLED decisive labels is no pass whatever the agreement."""
    labelled = {f"c{i}": {"label": "judge" if i % 2 else "run"} for i in range(12)}
    labelled["cx"] = {"label": "unclear"}
    right = {cid: row["label"] == "run" for cid, row in labelled.items()}
    assert judgeevals.score(right, labelled) == {"labelled": 12, "agreed": 12,
                                                 "agreement": 1.0, "passed": True}
    few = dict(list(labelled.items())[:4])
    assert judgeevals.score(right, few)["passed"] is False


def test_the_judge_call_is_the_verifiers_own():
    """`verifier.ask` is the one call a finish and a re-score both make: a reply that refutes
    the claim comes back as a refutation of it, a reply with no verdicts as None."""
    reply = {"verdicts": [{"id": "d1", "supported": False, "evidence": "absent"}]}
    seen: list = []

    def complete(messages, **kw):
        seen.append(kw["schema"])
        return Completion(text=json.dumps(reply))

    ref = SimpleNamespace(model="m", effort=None, temperature=None, max_tokens=None)
    claim = [{"id": "d1", "text": "t"}]
    verdicts, _c = verifier.ask(SimpleNamespace(complete=complete), ref, claim, "s", "tail",
                                "acts", purpose="test")
    assert seen == [verifier.VERDICT_SCHEMA]
    assert [o["id"] for o in verifier.refutations(verdicts, claim)] == ["d1"]


def test_collect_reads_every_retained_transcript(tmp_path):
    """`collect` walks routines and conversations alike and names a run `<home>:<stamp>`."""
    run = tmp_path / "routines" / "r" / "runs" / "20261201-000000"
    run.mkdir(parents=True)
    run.joinpath("transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in _run_events()), encoding="utf-8")
    server = server_config(routines_home=tmp_path / "routines",
                           conversations_home=tmp_path / "conversations")
    assert collect(server) == (1, 1)
    assert judgeevals.read_cases(server.routines_home)[0]["run_id"] == "r:20261201-000000"


def test_validate_names_a_judge_model_that_has_not_passed(tmp_path):
    """Silent while the set is too small to measure; once it is, a model never scored or
    scored below the bar is named, and a passing score silences it."""
    server = server_config(routines_home=tmp_path, system_model="m",
                           models={"m": SimpleNamespace(model="m")})
    cases = [{"id": f"c{i}"} for i in range(judgeevals.MIN_LABELLED)]
    judgeevals.add_cases(tmp_path, cases)
    assert unscored_judge_problem(server, {}) is None
    for c in cases:
        judgeevals.label(tmp_path, c["id"], "judge")
    assert "never scored" in (unscored_judge_problem(server, {}) or "")
    judgeevals.record_score(tmp_path, "m", {"labelled": 10, "agreed": 10, "agreement": 1.0,
                                            "passed": True})
    assert unscored_judge_problem(server, {}) is None


def test_the_console_reads_cases_without_their_transcript_and_records_a_label(api_client):
    """GET serves each case without the tail it was judged on; POST records a label; an
    unknown label is a 400."""
    c, tmp = api_client
    judgeevals.add_cases(tmp / "routines", judgecases.from_events("r:1", _run_events()))
    doc = c.get("/api/judge-evals").json()
    assert doc["counts"]["cases"] == 1 and "tail" not in doc["cases"][0]
    cid = doc["cases"][0]["id"]
    assert c.post("/api/judge-evals/label", json={"case": cid, "label": "judge"}).status_code == 200
    assert c.get("/api/judge-evals").json()["cases"][0]["label"] == "judge"
    assert c.post("/api/judge-evals/label", json={"case": cid, "label": "x"}).status_code == 400
