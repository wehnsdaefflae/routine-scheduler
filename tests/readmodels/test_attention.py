"""What of a run might need the operator: seven classes in the order the operator set, four read from
the engine's own record and three a run marks itself. Rows carry their content, a run may not
mark a derived class, and a damaged file costs its own rows only. Many runs are read in one fold."""

from __future__ import annotations

import json
from pathlib import Path

from health_rows import write_health
from rsched.readmodels.attention import (
    CLASSES,
    DERIVED,
    MARKED,
    attention_for_runs,
    classify_run,
)

TS = "20261114-120000"
RUN = f"a-routine:{TS}"


def _run(tmp_path: Path, *, slug: str = "a-routine", ts: str = TS,
         pending: list[dict] | None = None, result: str = "", **status) -> Path:
    """A routine dir with one run: its status.json, its result.md, its questions/pending."""
    routine = tmp_path / slug
    d = routine / "runs" / ts
    d.mkdir(parents=True)
    (d / "status.json").write_text(json.dumps({"run_id": f"{slug}:{ts}", **status}),
                                   encoding="utf-8")
    if result:
        (d / "result.md").write_text(result, encoding="utf-8")
    if pending:
        q = routine / "questions" / "pending"
        q.mkdir(parents=True)
        for rec in pending:
            (q / f"{rec['qid']}.json").write_text(json.dumps(rec), encoding="utf-8")
    return d


def _class(rows: list[dict], cid: str) -> list[dict]:
    return [r for r in rows if r["class"] == cid]


def _read(home: Path, run_dir: Path) -> list[dict]:
    """The run's rows with the health stream read, as every surface reads them."""
    return attention_for_runs(home, [run_dir])[str(run_dir)]


def test_the_seven_classes_are_the_operators_in_the_operators_order():
    """Each is derived from a record or marked by the run, never both, and says where its rows come
    from, so a label can be checked."""
    words = {"a": "decide", "b": "unexpected", "c": "communication", "d": "goal", "e": "block",
             "f": "pivot", "g": "dead"}
    assert [c["id"] for c in CLASSES] == list(words)
    for c in CLASSES:
        assert words[c["id"]] in c["label"].lower() and c["source"]
    assert (set(DERIVED), set(MARKED)) == (set("abde"), set("cfg"))


def test_a_met_goal_is_a_reached_one_with_its_evidence(tmp_path):
    """The evidence itself and not a reference to it; a goal still open is not reached."""
    d = _run(tmp_path, goals=[
        {"id": "b1", "text": "the digest is published", "status": "met",
         "evidence": "artifacts/digest-20261114.html, 14 links checked"},
        {"id": "b2", "text": "the funder replied", "status": "open", "remains": "no answer"},
    ])
    met = _class(classify_run(d), "d")
    assert len(met) == 1 and met[0]["id"] == "b1"
    assert "digest" in met[0]["text"]
    assert "14 links" in met[0]["detail"]


def test_an_open_or_dropped_goal_is_not_a_reached_one(tmp_path):
    """Withdrawn is not met either."""
    d = _run(tmp_path, goals=[{"id": "b1", "text": "x", "status": "open"},
                              {"id": "b2", "text": "y", "status": "dropped",
                               "dropped_by": "he withdrew it"}])
    assert _class(classify_run(d), "d") == []


def test_a_partial_finish_is_a_block_the_system_cannot_clear(tmp_path):
    """That is what the contract says partial means, so it is read and not guessed; the detail is
    the run's own summary."""
    d = _run(tmp_path, outcome="partial", state="done",
             result="**Process:** the portal refused the login.\n**Work:** nothing filed.")
    rows = _class(classify_run(d), "e")
    assert len(rows) == 1
    assert "portal refused" in rows[0]["detail"]


def test_an_ok_or_failed_finish_is_no_such_block(tmp_path):
    """A failure is an event of the engine's, not something the operator can clear."""
    for outcome in ("ok", "failed"):
        d = _run(tmp_path, ts=f"20261114-1200{outcome[:2]}", outcome=outcome, state="done",
                 result="s")
        assert _class(classify_run(d), "e") == [], outcome


def test_a_pending_ask_of_this_run_is_a_decision_with_its_options(tmp_path):
    """The ask's id names the run that filed it, so an older run's ask is not this one's; the
    choices are what the decision needs."""
    d = _run(tmp_path, pending=[
        {"qid": "q-20261114-120000-14", "question": "Which mailbox should I answer from?",
         "options": ["work", "personal"], "class": "closing", "mode": "deferred"},
        {"qid": "q-20261101-090000-3", "question": "an older run's ask",
         "options": ["x"], "class": "closing"},
    ])
    asks = _class(classify_run(d), "a")
    assert len(asks) == 1, "only the ask this run filed"
    assert "Which mailbox" in asks[0]["text"]
    assert "work" in asks[0]["detail"] and "personal" in asks[0]["detail"]


def test_a_blocking_ask_is_both_a_decision_and_a_block(tmp_path):
    """The classes are no partition: it must be decided, and the run cannot go on without it."""
    d = _run(tmp_path, pending=[
        {"qid": "q-20261114-120000-9", "question": "May I send it?", "options": ["yes", "no"],
         "class": "blocking", "mode": "deferred"}])
    assert {"a", "e"} <= {r["class"] for r in classify_run(d)}


def test_an_answered_ask_is_no_longer_a_decision(tmp_path):
    """Only the pending folder is read."""
    routine = tmp_path / "a-routine"
    d = _run(tmp_path)
    ans = routine / "questions" / "answered"
    ans.mkdir(parents=True)
    (ans / "q-20261114-120000-2.json").write_text(
        json.dumps({"qid": "q-20261114-120000-2", "question": "done?", "options": ["a"],
                    "answer": "a"}), encoding="utf-8")
    assert _class(classify_run(d), "a") == []


def test_an_event_this_run_filed_is_unexpected_and_carries_its_detail(tmp_path):
    """Joined on the run id: another run's failure is not this one's. Without the stream there is no
    such row, never a guess from the run's prose."""
    d = _run(tmp_path)
    write_health(tmp_path, [
        {"event": "budget_exhausted", "routine": "a-routine", "run_id": RUN,
         "detail": "turns exhausted at 60 of 60"},
        {"event": "run_failed", "routine": "other", "run_id": f"other:{TS}", "detail": "other"}])
    [row] = _class(_read(tmp_path, d), "b")
    assert row["text"] == "budget_exhausted" and "60 of 60" in row["detail"]
    assert _class(classify_run(d), "b") == []


def test_one_event_filed_again_and_again_is_one_row_with_its_count(tmp_path):
    """Thirty lines, nine of them the same word, would be longer and less useful than the narrative
    the block leads. The first detail is kept."""
    d = _run(tmp_path)
    write_health(tmp_path, [*[{"event": "cost_trend_degraded", "run_id": RUN,
                               "detail": f"reading {i}"} for i in range(5)],
                            {"event": "run_partial", "run_id": RUN, "detail": "one of these"}])
    rows = {r["text"]: r for r in _class(_read(tmp_path, d), "b")}
    assert {text: r["occurrences"] for text, r in rows.items()} == {
        "cost_trend_degraded": 5, "run_partial": 1}
    assert "reading 0" in rows["cost_trend_degraded"]["detail"]


def test_a_stream_line_that_is_no_record_is_skipped(tmp_path):
    """The torn line costs itself."""
    d = _run(tmp_path)
    path = write_health(tmp_path, [{"event": "run_partial", "run_id": RUN, "detail": "real"}])
    path.write_text("{not json\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    assert [r["text"] for r in _class(_read(tmp_path, d), "b")] == ["run_partial"]


def test_a_run_may_mark_a_pivot_a_dead_end_and_a_communication(tmp_path):
    """No record of the engine's holds these three."""
    d = _run(tmp_path, attention=[
        {"class": "f", "text": "switched from the API to the browser session",
         "detail": "the API has no endpoint for the seat map (checked 2026-11-14)"},
        {"class": "g", "text": "the 2019 archive cannot be reached",
         "detail": "every mirror 404s; a copy would have to be requested"},
        {"class": "c", "text": "answered a client's mail about the invoice",
         "detail": "sent 2026-11-14 12:04 from the work mailbox"},
    ])
    assert {r["class"] for r in classify_run(d)} == {"c", "f", "g"}
    assert any("browser session" in r["text"] for r in classify_run(d))


def test_a_marked_row_in_a_derived_class_is_dropped(tmp_path):
    """A run may not call its own work a reached goal or an unclearable block: those are read from
    the record."""
    d = _run(tmp_path, attention=[{"class": "d", "text": "I met the goal, honestly"},
                                  {"class": "e", "text": "and I was blocked, honestly"}],
             goals=[{"id": "b1", "text": "x", "status": "open"}], outcome="ok")
    assert classify_run(d) == []


def test_a_marked_row_with_an_unknown_class_or_no_text_is_dropped(tmp_path):
    """A malformed mark is no row."""
    d = _run(tmp_path, attention=[{"class": "z", "text": "something"}, {"class": "f"},
                                  "not a dict", {"text": "no class"}])
    assert classify_run(d) == []


def test_an_unreadable_question_file_is_skipped_not_fatal(tmp_path):
    """The readable ask beside it still shows."""
    d = _run(tmp_path, pending=[{"qid": "q-20261114-120000-1", "question": "real",
                                 "options": ["a"], "class": "closing"}])
    (tmp_path / "a-routine" / "questions" / "pending" / "broken.json").write_text(
        "{nope", encoding="utf-8")
    assert [r["text"] for r in classify_run(d) if r["class"] == "a"] == ["real"]


def test_a_run_whose_status_is_missing_or_unreadable_has_nothing_to_report(tmp_path):
    """These rows feed pages a person opens: a run with no readable record costs its own rows. Every
    run asked for still has its key."""
    missing = tmp_path / "r" / "runs" / "20261114-130000"
    torn = _run(tmp_path, slug="torn")
    (torn / "status.json").write_text("{not json", encoding="utf-8")
    good = _run(tmp_path, goals=[{"id": "b1", "text": "x", "status": "met", "evidence": "y"}])
    rows = attention_for_runs(tmp_path, [good, missing, torn])
    assert [len(rows[str(d)]) for d in (good, missing, torn)] == [1, 0, 0]
    assert _read(tmp_path, _run(tmp_path, ts="20261114-150000", outcome="ok")) == []


def test_rows_come_back_in_the_operators_order(tmp_path):
    """Decisions first and dead ends last, whatever order the record holds them in."""
    d = _run(
        tmp_path, outcome="partial", state="done", result="the portal was down",
        goals=[{"id": "b1", "text": "done", "status": "met", "evidence": "e"}],
        pending=[{"qid": "q-20261114-120000-4", "question": "which?", "options": ["a", "b"],
                  "class": "closing"}],
        attention=[{"class": "g", "text": "dead end"}, {"class": "f", "text": "pivot"},
                   {"class": "c", "text": "a mail went out"}],
    )
    assert [r["class"] for r in classify_run(d)] == ["a", "c", "d", "e", "f", "g"]


def test_the_stream_is_read_once_for_many_runs(tmp_path, monkeypatch):
    """A page of cards folds one run per routine, and a read per card would open the stream once per
    card on every refresh."""
    dirs = [_run(tmp_path, slug=f"r{i}") for i in range(1, 5)]
    write_health(tmp_path, [{"run_id": f"r1:{TS}", "event": "stall", "detail": "x"}])

    opens: list[str] = []
    real_open = Path.open

    def counting_open(self, *a, **k):
        if self.name == "health-events.jsonl":
            opens.append(str(self))
        return real_open(self, *a, **k)

    monkeypatch.setattr(Path, "open", counting_open)
    attention_for_runs(tmp_path, dirs)

    assert len(opens) == 1


def test_a_run_reads_the_same_alone_and_in_a_fold(tmp_path):
    """The fold is an optimisation and not a second classifier: a card may not say another thing
    than the run's own page."""
    d = _run(tmp_path, outcome="partial",
             goals=[{"id": "b1", "text": "published", "status": "met", "evidence": "digest.md"}])
    rows = [{"run_id": RUN, "event": "stall", "detail": x} for x in ("waited", "again")]
    write_health(tmp_path, [*rows, {"run_id": f"other:{TS}", "event": "noise"}])
    folded = _read(tmp_path, d)
    assert folded == classify_run(d, rows)
    assert [r["class"] for r in folded] == ["b", "d", "e"]


def test_a_settled_ask_and_a_late_summary_reach_the_next_read(tmp_path):
    """The fold is kept until a file it was read from changes, and both of these change after the
    run wrote its last status."""
    d = _run(tmp_path, outcome="partial",
             pending=[{"qid": f"q-{TS}-4", "question": "which?", "options": ["a"]}])
    assert [(r["class"], r["detail"]) for r in _read(tmp_path, d)][-1] == ("e", "")
    assert _class(_read(tmp_path, d), "a")
    (tmp_path / "a-routine" / "questions" / "pending" / f"q-{TS}-4.json").unlink()
    (d / "result.md").write_text("the portal refused the login", encoding="utf-8")
    [row] = _read(tmp_path, d)
    assert row["detail"] == "the portal refused the login"
