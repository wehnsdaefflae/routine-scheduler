"""F1049's convoy: a LIVE run rewrites its own status.json every turn, and most of this read model's sources are those files — so under a plain stat fingerprint the most-fetched read model in the console was invalid on nearly every request while anything ran, and the single-flight queue turned N concurrent readers into N serial recomputes of about a second and a half each (sixteen readers: a tenth of a second quiet against twenty-three seconds with one source churning). These pin the fix in both directions: a turn's bookkeeping must not invalidate, and everything that can change the ANSWER still must."""

from __future__ import annotations

import shutil
import threading

from rsched.core import memo
from rsched.core.paths import atomic_write_json
from rsched.readmodels.decisions import decisions_read
from run_builders import mk_run
from servers import make_test_server

RUN = "20260708-110000"


def _server(tmp_path):
    memo.reset()
    decisions_read._STATUS_ANSWER.clear()
    return make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"),
                            background_home=str(tmp_path / "background"))


def _projections(home) -> dict:
    """The projection table of ONE home — they are kept apart, so a bare length is a lie."""
    return decisions_read._STATUS_ANSWER.get(str(home), {})


class _Walks:
    """Catalog walks of the routine home, which is what a convoy is made of."""

    def __init__(self, monkeypatch):
        self.n = 0
        fresh = decisions_read._all_questions_fresh

        def counted(server, home_kind, home):
            if home_kind == "routine":
                self.n += 1
            return fresh(server, home_kind, home)

        monkeypatch.setattr(decisions_read, "_all_questions_fresh", counted)
        self._seen = 0

    def since(self) -> int:
        delta, self._seen = self.n - self._seen, self.n
        return delta


def _pending(routine_dir, qid, **extra):
    atomic_write_json(routine_dir / "questions" / "pending" / f"{qid}.json",
                      {"qid": qid, "question": f"{qid}?", "options": [], "mode": "deferred",
                       **extra})


def test_a_live_runs_turn_writes_cost_no_walk(tmp_path, make_routine, monkeypatch):
    """The convoy's cause: a run writing turn/usage/elapsed_s changes nothing this view
    derives, so the cached list must still be vouched for.
    """
    d = make_routine(slug="apir")
    server = _server(tmp_path)
    walks = _Walks(monkeypatch)
    _pending(d, "q1", asked=RUN)
    mk_run(d, RUN, "running", turn=1)
    assert [q["qid"] for q in decisions_read.open_decisions(server)] == ["q1"]
    assert walks.since() == 1

    for turn in range(2, 12):          # ten turns of an ordinary run
        mk_run(d, RUN, "running", turn=turn, usage={"in": turn * 100}, elapsed_s=turn * 7.0)
        assert [q["qid"] for q in decisions_read.open_decisions(server)] == ["q1"]
    assert walks.since() == 0, "a turn's bookkeeping re-walked the catalog"


def test_a_question_appearing_mid_run_still_misses(tmp_path, make_routine, monkeypatch):
    """The other direction, and the reason this is a projection and not an exclusion: the
    fields that decide the answer are read, so a blocking question appearing on the SAME
    status.json is seen at once.
    """
    d = make_routine(slug="apir")
    server = _server(tmp_path)
    walks = _Walks(monkeypatch)
    mk_run(d, RUN, "running", turn=4)
    assert decisions_read.open_decisions(server) == [] and walks.since() == 1

    mk_run(d, RUN, "waiting_user", turn=5,
           question={"qid": "q-b", "question": "Block?", "options": []})
    assert [q["qid"] for q in decisions_read.open_decisions(server)] == ["q-b"]
    assert walks.since() == 1, "a blocking question appearing did not invalidate"

    # and answered away again, on the same file
    mk_run(d, RUN, "finished", turn=6)
    assert decisions_read.open_decisions(server) == []
    assert walks.since() == 1, "the question leaving did not invalidate"


def test_a_second_question_on_an_unchanged_state_still_misses(tmp_path, make_routine,
                                                              monkeypatch):
    """The `question` field carries its own weight. A run that asks, is answered and asks
    AGAIN never leaves `waiting_user` between the two, so a projection reading only `state`
    would serve the first question's card for the second — isolated here, because every
    other guard moves state and question together and the state would answer for both.
    """
    d = make_routine(slug="apir")
    server = _server(tmp_path)
    walks = _Walks(monkeypatch)
    mk_run(d, RUN, "waiting_user", turn=3,
           question={"qid": "q-one", "question": "First?", "options": []})
    assert [q["qid"] for q in decisions_read.open_decisions(server)] == ["q-one"]
    walks.since()

    mk_run(d, RUN, "waiting_user", turn=4,
           question={"qid": "q-two", "question": "Second?", "options": []})
    assert [q["qid"] for q in decisions_read.open_decisions(server)] == ["q-two"]
    assert walks.since() == 1, "a new question on an unchanged state was never seen"


def test_a_runs_state_still_reaches_a_deferred_records_link(tmp_path, make_routine,
                                                            monkeypatch):
    """`run_state` is read off the same file and shown on the card, so a state change must
    invalidate even when no question moved.
    """
    d = make_routine(slug="apir")
    server = _server(tmp_path)
    walks = _Walks(monkeypatch)
    _pending(d, "q1", asked=RUN)
    mk_run(d, RUN, "running", turn=2)
    assert decisions_read.open_decisions(server)[0]["run_state"] == "running"
    walks.since()

    mk_run(d, RUN, "finished", turn=9)
    assert decisions_read.open_decisions(server)[0]["run_state"] == "finished"
    assert walks.since() == 1


def test_concurrent_readers_under_a_live_run_cost_one_walk(tmp_path, make_routine,
                                                           monkeypatch):
    """The convoy itself. Sixteen readers arrive while a run writes its status as fast as it
    can; before the fix each rejected the leader's result and recomputed in series.
    """
    d = make_routine(slug="apir")
    server = _server(tmp_path)
    walks = _Walks(monkeypatch)
    _pending(d, "q1", asked=RUN)
    mk_run(d, RUN, "running", turn=1)
    decisions_read.open_decisions(server)      # prime
    walks.since()

    stop = threading.Event()

    def churn():
        turn = 2
        while not stop.is_set():
            mk_run(d, RUN, "running", turn=turn, usage={"in": turn})
            turn += 1

    writer = threading.Thread(target=churn, daemon=True)
    writer.start()
    try:
        seen: list[int] = []
        lock = threading.Lock()

        def read():
            qs = decisions_read.open_decisions(server)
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
    assert walks.since() == 0, "concurrent readers re-walked while a run wrote its status"


def test_a_vanished_run_leaves_no_projection_behind(tmp_path, make_routine, monkeypatch):
    """Retention deletes run dirs for the life of the instance, so the per-file projection
    table is pruned to the sources that still exist — it must not grow forever.
    """
    d = make_routine(slug="apir")
    server = _server(tmp_path)
    _Walks(monkeypatch)
    for n in range(4):
        mk_run(d, f"2026070{n}-110000", "finished", turn=1)
    decisions_read.open_decisions(server)
    assert len(_projections(server.routines_home)) == 4

    shutil.rmtree(d / "runs" / "20260701-110000")
    decisions_read.open_decisions(server)
    assert len(_projections(server.routines_home)) == 3
    assert all("20260701-110000" not in k for k in _projections(server.routines_home))


def test_each_home_prunes_only_its_own_projections(tmp_path, make_routine, monkeypatch):
    """The homes are walked one after another off ONE table. Keyed in common, the second
    home's pass read the first home's entries as vanished and deleted every one of them —
    so each home re-read all of its status files on every request, which is the cost this
    whole change exists to remove.
    """
    d = make_routine(slug="apir")
    server = _server(tmp_path)
    _Walks(monkeypatch)
    conv = server.conversations_home / "chat"
    (conv / "questions" / "pending").mkdir(parents=True)
    (conv / "routine.yaml").write_text("name: chat\nslug: chat\n", encoding="utf-8")
    mk_run(d, RUN, "finished", turn=1)
    mk_run(conv, RUN, "finished", turn=1)

    decisions_read.open_decisions(server)
    assert len(_projections(server.routines_home)) == 1
    assert len(_projections(server.conversations_home)) == 1


def test_an_unreadable_status_file_is_not_a_crash(tmp_path, make_routine, monkeypatch):
    """A status.json caught mid-write (or truncated by a kill) must leave the page working:
    the projection reads it as "nothing to say" rather than raising into every reader.
    """
    d = make_routine(slug="apir")
    server = _server(tmp_path)
    _Walks(monkeypatch)
    _pending(d, "q1", asked=RUN)
    run = mk_run(d, RUN, "running", turn=1)
    decisions_read.open_decisions(server)

    (run / "status.json").write_text("{not json", encoding="utf-8")
    assert [q["qid"] for q in decisions_read.open_decisions(server)] == ["q1"]
    assert decisions_read._status_answer(run / "status.json") == ()
