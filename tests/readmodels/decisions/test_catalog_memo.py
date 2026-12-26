"""The list of open decisions is the most-read model of the console: five surfaces, once per open tab,
on every event. A call over unchanged sources walks no catalog, a live run's bookkeeping changes
none of them, whatever can change the answer is seen at once, and concurrent readers share one
walk."""

from __future__ import annotations

import shutil
import threading

import pytest
import yaml

from helpers import seed_report
from rsched.core import memo
from rsched.core.paths import atomic_write_json
from rsched.items.records import SELF_AUDIT_SLUG
from rsched.readmodels.decisions import catalog, ledger, sources
from run_builders import mk_run
from servers import make_test_server

RUN = "20260708-110000"


@pytest.fixture
def server(tmp_path, make_routine):
    """One routine, `apir`, and two empty homes beside it."""
    memo.reset()
    sources._STATUS_ANSWER.clear()
    make_routine(slug="apir")
    return make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"),
                            background_home=str(tmp_path / "background"))


@pytest.fixture
def apir(server):
    return server.routines_home / "apir"


def _projections(home) -> dict:
    """The projection table of one home: they are kept apart."""
    return sources._STATUS_ANSWER.get(str(home), {})


class _Walks:
    """Counts the catalog walks per home kind and the ledger reads."""

    def __init__(self, monkeypatch):
        self.homes: list[str] = []
        self.audit = 0
        fresh = catalog._walk_home
        audit_fresh = ledger._read_decisions

        def counted(server, home_kind, home):
            self.homes.append(home_kind)
            return fresh(server, home_kind, home)

        def counted_audit(rdir):
            self.audit += 1
            return audit_fresh(rdir)

        monkeypatch.setattr(catalog, "_walk_home", counted)
        monkeypatch.setattr(ledger, "_read_decisions", counted_audit)
        self._seen = 0

    def routine_walks(self) -> int:
        """Routine-home walks since the previous call."""
        now = self.homes.count("routine")
        delta, self._seen = now - self._seen, now
        return delta


@pytest.fixture
def walks(server, monkeypatch) -> _Walks:
    return _Walks(monkeypatch)


def _pending(routine_dir, qid, **extra):
    atomic_write_json(routine_dir / "questions" / "pending" / f"{qid}.json",
                      {"qid": qid, "question": f"{qid}?", "options": [], "mode": "deferred",
                       **extra})


def _write_routine(home, slug, **extra):
    d = home / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "routine.yaml").write_text(yaml.safe_dump({"name": slug, "slug": slug, "enabled": True,
                                                    **extra}), encoding="utf-8")
    return d


def _open(server) -> dict[str, dict]:
    return {q["qid"]: q for q in catalog.open_decisions(server)}


def test_unchanged_sources_reuse_the_walk_and_hand_out_copies(server, apir, walks):
    """What a caller does to its rows never reaches the next one."""
    _pending(apir, "q1")
    first = catalog.open_decisions(server)
    assert [q["qid"] for q in first] == ["q1"]
    assert walks.homes == ["routine", "conversation", "background"] and walks.audit == 1
    first[0]["poisoned"] = True
    again = catalog.open_decisions(server)
    assert walks.homes == ["routine", "conversation", "background"] and walks.audit == 1
    assert again[0]["qid"] == "q1" and "poisoned" not in again[0]


def test_each_kind_of_source_change_misses_exactly_once(server, apir, walks, tmp_path):
    """A record, an answer in the inbox, a snooze, a run's question and its end, a routine arriving
    in two steps and leaving; and the other homes are never walked again for it."""

    assert _open(server) == {} and walks.routine_walks() == 1
    assert _open(server) == {} and walks.routine_walks() == 0

    # a new deferred record
    _pending(apir, "q1", asked=RUN)
    assert "q1" in _open(server) and walks.routine_walks() == 1
    # its answer landing in the inbox flips it to answered — the inbox dir is a source
    atomic_write_json(apir / "inbox" / "answer-q1.json", {"qid": "q1", "text": "yes", "source": "web"})
    assert _open(server)["q1"]["answered"] is True and walks.routine_walks() == 1
    # a snooze is a rewrite of the record itself
    _pending(apir, "q1", asked=RUN, snoozed_until="2999-01-01T00:00:00+00:00")
    assert _open(server)["q1"]["snoozed"] is True and walks.routine_walks() == 1
    # a run armed on the record's `asked`: a blocking question appears and the deferred record
    # links back to the run's live state
    mk_run(apir, RUN, "waiting_user", question={"qid": "q-b", "question": "Block?", "options": []})
    qs = _open(server)
    assert qs["q-b"]["mode"] == "blocking" and qs["q1"]["run_state"] == "waiting_user"
    assert walks.routine_walks() == 1
    # the run's status.json rewritten (it finished) — nothing else moved, and it is still seen:
    # the blocking item leaves, the linked state follows
    mk_run(apir, RUN, "finished")
    qs = _open(server)
    assert "q-b" not in qs and qs["q1"]["run_state"] == "finished"
    assert walks.routine_walks() == 1
    # a routine dir appearing in two steps: the mkdir stamps the home, the yaml lands only
    # after a call has already listed the dir — the per-subdir routine.yaml marker sees it
    new = tmp_path / "routines" / "later"
    (new / "questions" / "pending").mkdir(parents=True)
    _pending(new, "q-later")
    assert "q-later" not in _open(server) and walks.routine_walks() == 1   # listed, not a routine yet
    _write_routine(tmp_path / "routines", "later")
    assert _open(server)["q-later"]["routine"] == "later" and walks.routine_walks() == 1
    # and vanishing
    shutil.rmtree(new)
    assert "q-later" not in _open(server) and walks.routine_walks() == 1
    # nothing changed → no walk, and the other homes never re-walked at all
    _open(server)
    assert walks.routine_walks() == 0
    assert walks.homes.count("conversation") == 1 and walks.homes.count("background") == 1


def test_a_live_runs_turn_writes_cost_no_walk(server, apir, walks):
    """A run writes its turn, usage and time every turn, and none of them is part of any row: a list
    invalid while anything runs would queue every reader for a walk of its own."""
    _pending(apir, "q1", asked=RUN)
    mk_run(apir, RUN, "running", turn=1)
    assert [q["qid"] for q in catalog.open_decisions(server)] == ["q1"]
    assert walks.routine_walks() == 1

    for turn in range(2, 12):          # ten turns of an ordinary run
        mk_run(apir, RUN, "running", turn=turn, usage={"in": turn * 100}, elapsed_s=turn * 7.0)
        assert [q["qid"] for q in catalog.open_decisions(server)] == ["q1"]
    assert walks.routine_walks() == 0


def test_a_question_appearing_mid_run_still_misses(server, apir, walks):
    """The fields that decide the answer are read out of the same file."""
    mk_run(apir, RUN, "running", turn=4)
    assert catalog.open_decisions(server) == [] and walks.routine_walks() == 1

    mk_run(apir, RUN, "waiting_user", turn=5,
           question={"qid": "q-b", "question": "Block?", "options": []})
    assert [q["qid"] for q in catalog.open_decisions(server)] == ["q-b"]
    assert walks.routine_walks() == 1

    # and answered away again, on the same file
    mk_run(apir, RUN, "finished", turn=6)
    assert catalog.open_decisions(server) == []
    assert walks.routine_walks() == 1


def test_a_second_question_on_an_unchanged_state_still_misses(server, apir, walks):
    """A run that asks, is answered and asks again never leaves `waiting_user` in between: read by
    its state alone, the first card would be served for the second question."""
    mk_run(apir, RUN, "waiting_user", turn=3,
           question={"qid": "q-one", "question": "First?", "options": []})
    assert [q["qid"] for q in catalog.open_decisions(server)] == ["q-one"]
    walks.routine_walks()

    mk_run(apir, RUN, "waiting_user", turn=4,
           question={"qid": "q-two", "question": "Second?", "options": []})
    assert [q["qid"] for q in catalog.open_decisions(server)] == ["q-two"]
    assert walks.routine_walks() == 1


def test_a_runs_state_still_reaches_a_deferred_records_link(server, apir, walks):
    """The card shows the state of the run that asked, so its change counts though no question
    moved."""
    _pending(apir, "q1", asked=RUN)
    mk_run(apir, RUN, "running", turn=2)
    assert catalog.open_decisions(server)[0]["run_state"] == "running"
    walks.routine_walks()

    mk_run(apir, RUN, "finished", turn=9)
    assert catalog.open_decisions(server)[0]["run_state"] == "finished"
    assert walks.routine_walks() == 1


def test_concurrent_readers_of_a_changed_home_share_one_walk(server, apir, walks, monkeypatch):
    """The leader's walk is held open until the second reader has had every chance to start one of its
    own; it waits for the leader's instead, and both get the answer."""
    _pending(apir, "q1")
    counted, inside, second = catalog._walk_home, threading.Event(), threading.Event()

    def held(srv, kind, home):
        if kind == "routine":
            (second if inside.is_set() else inside).set()
            second.wait(0.3)
        return counted(srv, kind, home)

    monkeypatch.setattr(catalog, "_walk_home", held)
    seen: list[list[str]] = []

    def read():
        seen.append(list(_open(server)))

    leader, follower = threading.Thread(target=read), threading.Thread(target=read)
    leader.start()
    assert inside.wait(10)
    follower.start()
    for reader in (leader, follower):
        reader.join(10)
    assert seen == [["q1"], ["q1"]]
    assert walks.routine_walks() == 1


def test_a_walk_that_raised_is_not_the_answer_of_the_next_reader(server, apir, monkeypatch):
    """Nothing is kept of it, and the next call walks again."""
    _pending(apir, "q1")
    with monkeypatch.context() as broken:
        broken.setattr(catalog, "_walk_home", lambda *_a: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            catalog.open_decisions(server)
    assert list(_open(server)) == ["q1"]


def test_readers_under_a_live_run_cost_no_walk_at_all(server, apir, walks):
    """Sixteen of them, while the run writes its status as fast as it can."""
    _pending(apir, "q1", asked=RUN)
    mk_run(apir, RUN, "running", turn=1)
    catalog.open_decisions(server)      # prime
    walks.routine_walks()

    stop = threading.Event()

    def churn():
        turn = 2
        while not stop.is_set():
            mk_run(apir, RUN, "running", turn=turn, usage={"in": turn})
            turn += 1

    writer = threading.Thread(target=churn, daemon=True)
    writer.start()
    try:
        seen: list[int] = []
        lock = threading.Lock()

        def read():
            qs = catalog.open_decisions(server)
            with lock:
                seen.append(len(qs))

        readers = [threading.Thread(target=read) for _ in range(16)]
        for t in readers:
            t.start()
        for t in readers:
            t.join()
    finally:
        stop.set()
        writer.join(timeout=5)

    assert seen == [1] * 16
    assert walks.routine_walks() == 0


def test_a_vanished_run_leaves_no_projection_behind(server, apir):
    """Retention removes run dirs for the life of the instance."""
    for n in range(4):
        mk_run(apir, f"2026070{n}-110000", "finished", turn=1)
    catalog.open_decisions(server)
    assert len(_projections(server.routines_home)) == 4

    shutil.rmtree(apir / "runs" / "20260701-110000")
    catalog.open_decisions(server)
    assert len(_projections(server.routines_home)) == 3
    assert all("20260701-110000" not in k for k in _projections(server.routines_home))


def test_each_home_prunes_only_its_own_projections(server, apir):
    """In one table each home's pass would read the others' entries as vanished, and every request
    would re-read every status file."""
    conv = server.conversations_home / "chat"
    (conv / "questions" / "pending").mkdir(parents=True)
    (conv / "routine.yaml").write_text("name: chat\nslug: chat\n", encoding="utf-8")
    mk_run(apir, RUN, "finished", turn=1)
    mk_run(conv, RUN, "finished", turn=1)

    catalog.open_decisions(server)
    assert len(_projections(server.routines_home)) == 1
    assert len(_projections(server.conversations_home)) == 1


def test_a_status_caught_mid_write_leaves_the_page_working(server, apir):
    """It says nothing, and the records beside it still show."""
    _pending(apir, "q1", asked=RUN)
    run = mk_run(apir, RUN, "running", turn=1)
    catalog.open_decisions(server)

    (run / "status.json").write_text("{not json", encoding="utf-8")
    assert [q["qid"] for q in catalog.open_decisions(server)] == ["q1"]
    assert sources._status_answer(run / "status.json") == ()


def test_a_change_in_one_home_walks_that_home_alone(server, walks, tmp_path):
    """And each row keeps the marker of the home it came from."""
    conv = _write_routine(tmp_path / "conversations", "conv1")
    task = _write_routine(tmp_path / "background", "task1", owner={"slug": "conv1"})
    _pending(conv, "q-conv")
    _pending(task, "q-task")
    by = _open(server)
    assert by["q-conv"]["conversation"] is True
    assert by["q-task"]["background"] is True and by["q-task"]["owner"] == "conv1"
    assert walks.homes == ["routine", "conversation", "background"]
    _pending(conv, "q-conv-2")
    assert "q-conv-2" in {q["qid"] for q in catalog.open_decisions(server)}
    assert walks.homes == ["routine", "conversation", "background", "conversation"]


def test_a_new_report_reads_the_ledger_and_walks_no_home(server, walks, tmp_path):
    """Its decisions come from the item stream, which no routine's files move."""
    audit = tmp_path / "routines" / SELF_AUDIT_SLUG / "audit"

    assert _open(server) == {} and walks.audit == 1
    seed_report(audit.parent,
                      {"generated": "2026-09-14T08:00:00+00:00",
                       "decisions": [{"id": "D1", "title": "Pick", "options": ["a", "b"]}]})
    assert _open(server)["audit:D1"]["meta"] is True and walks.audit == 2
    walks.routine_walks()
    # the report rewritten with the decision settled: only the audit memo misses — the
    # routine home's sources did not move
    seed_report(audit.parent,
                      {"generated": "2026-09-14T09:00:00+00:00",
                       "decisions": [{"id": "D1", "title": "Pick", "options": ["a", "b"],
                                      "status": "settled"}]})
    assert "audit:D1" not in _open(server) and walks.audit == 3 and walks.routine_walks() == 0
