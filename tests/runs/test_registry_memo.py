"""The catalog's memo: a scan re-reads only what changed on disk, hands out private copies, forgets
what is gone, and holds up under threads that share it."""

from __future__ import annotations

import shutil
import threading

import pytest

from helpers import tmp_server
from rsched.core.paths import atomic_write_json
from rsched.runs import registry
from run_builders import mk_run


def _run(routine_dir, ts, state, summary=""):
    return mk_run(routine_dir, ts, state, pid=999999, usage={"in": 5, "out": 2}, summary=summary)


@pytest.fixture
def catalog(tmp_path):
    """The home's catalog as a scan gives it NOW."""
    server = tmp_server(tmp_path, create=False)
    return lambda: registry.scan(server)


def test_a_caller_cannot_change_what_the_next_scan_answers(make_routine, catalog):
    _run(make_routine(slug="memo"), "20260707-070000", "running")
    first = catalog()["memo"]
    first.runs[0].usage["out"] = 999_999
    first.cfg.name = "clobbered"
    again = catalog()["memo"]
    assert again.runs[0].usage == {"in": 5, "out": 2}
    assert again.cfg.name == "Test memo"


def test_a_rewritten_status_shows_on_the_next_scan(make_routine, catalog):
    """The engine replaces the file whole, by renaming a new one over it."""
    run_dir = _run(make_routine(slug="memo"), "20260707-070000", "running")
    assert catalog()["memo"].runs[0].state == "running"
    atomic_write_json(run_dir / "status.json", {"state": "finished", "turn": 9})
    (run_dir / "result.md").write_text("done", encoding="utf-8")
    run = catalog()["memo"].runs[0]
    assert (run.state, run.turn, run.summary) == ("finished", 9, "done")


def test_a_question_its_answer_and_a_config_edit_each_show_on_the_next_scan(make_routine, catalog):
    """An answer lands in the inbox, not beside its question, so both directories are watched."""
    d = make_routine(slug="memoq")
    assert catalog()["memoq"].open_questions == []

    qdir = d / "questions" / "pending"
    qdir.mkdir(parents=True)
    atomic_write_json(qdir / "q-1.json", {"qid": "q-1", "question": "carry on?"})
    assert catalog()["memoq"].open_questions[0]["qid"] == "q-1"
    atomic_write_json(d / "inbox" / "answer-q-1.json", {"answer": "yes"})
    assert catalog()["memoq"].open_questions[0]["answered"] is True

    raw = (d / "routine.yaml").read_text(encoding="utf-8")
    (d / "routine.yaml").write_text(raw.replace("enabled: true", "enabled: false"),
                                    encoding="utf-8")
    assert catalog()["memoq"].cfg.enabled is False


def test_a_recipe_that_vanishes_or_arrives_shows_on_the_next_scan(make_routine, catalog):
    """A missing main.md is one of the problems a config load reports, so the file is part of
    what the memo watches though the config never reads its text.
    """
    d = make_routine(slug="recipe")

    def missing() -> list[str]:
        return [p for p in catalog()["recipe"].problems if "main.md" in p]

    assert missing() == []
    (d / "main.md").unlink()
    assert missing()
    (d / "main.md").write_text("# recipe\n", encoding="utf-8")
    assert missing() == []


def test_a_deleted_routine_leaves_no_entry_behind(make_routine, catalog):
    """Its runs are pruned with it. They are read only on demand, so one is read first: over an
    empty memo the last assertion would prove nothing.
    """
    d = make_routine(slug="gone")
    run = _run(d, "20260707-070000", "finished")
    assert [r.ts for r in catalog()["gone"].runs] == ["20260707-070000"]
    assert str(d) in registry._cfg_memo
    assert str(run) in registry._run_memo
    shutil.rmtree(d)
    assert "gone" not in catalog()
    assert str(d) not in registry._cfg_memo
    assert all(not k.startswith(str(d)) for k in registry._run_memo)


def test_a_burst_of_cold_config_loads_loads_once(make_routine, monkeypatch):
    """Every web request path loads a config, and after a restart the memo is cold: callers
    that each ran a full load would starve each other. The first one's load answers all of
    them.
    """
    d = make_routine(slug="busy")
    registry._cfg_memo.clear()
    entered, release = threading.Event(), threading.Event()
    loads: list[int] = []
    real = registry.load_routine

    def slow_load(path):
        loads.append(1)
        entered.set()
        release.wait(5)
        return real(path)

    monkeypatch.setattr(registry, "load_routine", slow_load)
    out: list[tuple] = []
    threads = [threading.Thread(target=lambda: out.append(registry.load_config(d)))
               for _ in range(6)]
    for t in threads:
        t.start()
    assert entered.wait(5)     # the leader is inside load_routine; the rest queue on its key…
    release.set()              # …and read its entry instead of loading again
    for t in threads:
        t.join(5)
    assert loads == [1]
    assert len(out) == 6 and all(cfg is not None and cfg.slug == "busy" for cfg, _ in out)


def test_pruning_survives_an_insert_from_another_thread(tmp_path):
    """Iterating a dict that another thread grows raises. This one grows while it is iterated,
    which stands in for that thread: the prune snapshots its keys in one step instead.
    """

    class InsertsWhileIterated(dict):
        def __iter__(self):
            it = super().__iter__()
            first = next(it)
            self[f"{tmp_path}/late"] = "inserted by another thread"
            yield first
            yield from it

    memo = InsertsWhileIterated({f"{tmp_path}/gone": 1, f"{tmp_path}/kept": 2, "/else/x": 3})
    registry._prune(memo, tmp_path, {f"{tmp_path}/kept"})
    assert f"{tmp_path}/gone" not in memo
    assert memo[f"{tmp_path}/kept"] == 2 and memo["/else/x"] == 3
