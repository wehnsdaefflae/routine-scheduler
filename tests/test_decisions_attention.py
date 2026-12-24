"""D289 on the Decisions page: each open row carries its ASKING run's attention rows, minus the
row for that very ask (the card is the ask), and a settled row or one with no run carries none."""

from __future__ import annotations

import json
from types import SimpleNamespace

from rsched.readmodels.decisions.decisions_window import with_attention

TS = "20261209-101500"


def _server(tmp_path):
    home = tmp_path / "routines"
    run = home / "alpha" / "runs" / TS
    run.mkdir(parents=True)
    (run / "status.json").write_text(json.dumps({
        "run_id": f"alpha:{TS}",
        "goals": [{"id": "g1", "text": "ship the report", "status": "met",
                   "evidence": "report.md written"}]}), encoding="utf-8")
    pending = home / "alpha" / "questions" / "pending"
    pending.mkdir(parents=True)
    for n, question in ((1, "Which venue?"), (2, "Which date?")):
        (pending / f"q-{TS}-{n}.json").write_text(json.dumps({
            "qid": f"q-{TS}-{n}", "question": question, "options": ["a", "b"]}),
            encoding="utf-8")
    return SimpleNamespace(routines_home=home, conversations_home=tmp_path / "c",
                           background_home=tmp_path / "b")


def test_an_open_row_leads_with_its_run_rows_but_not_its_own_ask(tmp_path):
    server = _server(tmp_path)
    rows = with_attention(server, [
        {"qid": f"q-{TS}-1", "routine": "alpha", "run_id": f"alpha:{TS}", "mode": "deferred"}])
    att = rows[0]["attention"]
    assert [(r["class"], r["id"]) for r in att] == [("a", f"q-{TS}-2"), ("d", "g1")]
    assert att[1]["detail"] == "report.md written"       # self-contained, never an id alone


def test_a_settled_row_or_one_without_a_run_carries_none(tmp_path):
    server = _server(tmp_path)
    items = [{"qid": f"q-{TS}-1", "routine": "alpha", "run_id": f"alpha:{TS}", "settled": True},
             {"qid": "q-x", "routine": "alpha"}]
    assert with_attention(server, items) == items
