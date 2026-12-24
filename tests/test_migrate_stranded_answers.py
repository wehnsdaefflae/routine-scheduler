"""The one-shot boot migration re-files an answer a revise leg consumed as a HELD decision, and
leaves alone one a run read later, an access decision, and anything already in flight."""

import json
from types import SimpleNamespace

from rsched.core.paths import atomic_write_json, read_json
from rsched.daemon.migrate_stranded_answers import RECORD, run_migration
from rsched.messages import answerfile

NOTE = ("this run already ENDED (status partial) and is resumed for a RECIPE REVISION only — "
        "not a follow-up.")


def _ev(kind, ts, **payload):
    return {"type": kind, "ts": ts, "payload": payload}


def _run(d, run, events):
    (d / "runs" / run).mkdir(parents=True)
    (d / "runs" / run / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events))


def _archive(d, qid, **extra):
    atomic_write_json(d / "questions" / "answered" / f"{qid}.json",
                      {"qid": qid, "question": f"Ask {qid}?", "options": ["a", "b"],
                       "asked": "20261209-020004", "answered": True, "answer": f"ans {qid}",
                       "answer_source": "web", "answered_ts": "2026-12-09T03:05:00+01:00",
                       "consumed": "2026-12-09T03:08:30+01:00", **extra})


def _revise_run(d, run, qids):
    _run(d, run, [_ev("finish", "2026-12-09T03:05:14+01:00", status="partial"),
                  *(_ev("answer", "2026-12-09T03:08:30+01:00", qid=q, text=f"ans {q}")
                    for q in qids),
                  _ev("user_injection", "2026-12-09T03:08:30+01:00", text=NOTE),
                  _ev("finish", "2026-12-09T03:09:24+01:00", status="partial")])


def test_a_revise_legs_answer_comes_back_held_and_the_rest_stay(make_routine, tmp_path):
    d = make_routine(slug="strand")
    for qid in ("q-lost", "q-later", "q-grant"):
        _archive(d, qid, **({"request": ["util:x"]} if qid == "q-grant" else {}))
    _revise_run(d, "20261209-020004", ["q-lost", "q-later", "q-grant"])
    # a fresh run that DID read q-later afterwards, and an ordinary first-leg answer
    _run(d, "20261210-020001", [_ev("answer", "2026-12-10T02:00:05+01:00", qid="q-later"),
                                _ev("answer", "2026-12-10T02:00:05+01:00", qid="q-fine"),
                                _ev("finish", "2026-12-10T02:09:00+01:00", status="ok")])
    record = run_migration(SimpleNamespace(routines_home=tmp_path / "routines"))
    assert [r["qid"] for r in record["refiled"]] == ["q-lost"]
    assert {r["qid"]: r["why"] for r in record["skipped"]} == {
        "q-later": "a run read an answer to it after the strand",
        "q-grant": "an access decision, applied when it was clicked"}
    pending = read_json(d / "questions" / "pending" / "q-lost.json")
    assert pending["question"] == "Ask q-lost?" and "answer" not in pending
    answer = answerfile.read(d, "q-lost")
    assert answer["text"] == "ans q-lost" and answer["ts"] == "2026-12-09T03:05:00+01:00"
    assert "2026-12-09" in answerfile.held(answer)
    assert not answerfile.path(d, "q-later").exists()
    assert read_json(tmp_path / "routines" / RECORD) == record


def test_it_runs_once(make_routine, tmp_path):
    d = make_routine(slug="strand")
    _archive(d, "q-lost")
    _revise_run(d, "20261209-020004", ["q-lost"])
    server = SimpleNamespace(routines_home=tmp_path / "routines")
    assert run_migration(server) is not None
    answerfile.path(d, "q-lost").unlink()      # settled meanwhile
    assert run_migration(server) is None
    assert not answerfile.path(d, "q-lost").exists()
