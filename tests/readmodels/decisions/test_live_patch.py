"""A blocking question that proposes a config change can be judged where it is asked: the live copy the
run publishes while it waits carries the change and the routine it is for."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from helpers import server_for
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.asks import protocol
from rsched.engine.loop.runtime import run_routine
from rsched.readmodels.decisions.catalog import open_decisions
from scripted_endpoint import finish

TS = "20260708-070000"

PATCH = {"budgets": {"max_turns": 120}}


@pytest.fixture
def ask(make_routine, scripted, monkeypatch):
    """Run one blocking ask of the routine `asker` and return the question it published: read, and
    answered, in place of the waiting run's own first pause."""
    d = make_routine(slug="asker", budgets={"ask_timeout_min": 1})

    def run(question: str, **over) -> dict:
        published: list[dict] = []

        def pause(_seconds: float) -> None:
            live = read_json(d / "runs" / TS / "status.json")["question"]
            published.append(live)
            atomic_write_json(d / "inbox" / f"answer-{live['qid']}.json",
                              {"qid": live["qid"], "text": "yes", "source": "web"})

        monkeypatch.setattr(protocol, "time",
                            SimpleNamespace(**{**vars(time), "sleep": pause}))
        scripted([{"say": "propose it", "kind": "ask_user", "mode": "blocking",
                   "question": question, **over}, finish()])
        assert run_routine(d, server_for(d), run_ts=TS)[0] == "ok"
        [live] = published
        return live

    return run


def test_a_blocking_proposal_publishes_the_change_with_the_question(ask):
    """Without it the card shows a question whose proposal it cannot see. The routine named is where
    its apply goes."""
    live = ask("Raise the turn budget to 120?", config_patch=PATCH)
    assert (live["config_patch"], live["routine"]) == (PATCH, "asker")
    assert live.get("conversation") is not True


def test_a_proposal_for_another_routine_publishes_its_target(ask, make_routine):
    """The card names the routine it would change, and what remains of the body is the change."""
    make_routine(slug="other")
    live = ask("Raise other's budget?",
               config_patch={"routine": "other", "budgets": {"max_turns": 90}})
    assert live["config_target"] == "other"
    assert live["config_patch"] == {"budgets": {"max_turns": 90}}


def test_a_plain_blocking_ask_publishes_no_change(ask):
    """So its card grows no control to apply one."""
    assert not {"config_patch", "config_target"} & set(ask("Which folder?"))


def test_the_decisions_row_of_a_waiting_run_carries_the_change(make_routine):
    """Its live row, which is not the durable record."""
    d = make_routine(slug="liverow")
    run_dir = d / "runs" / TS
    run_dir.mkdir(parents=True, exist_ok=True)
    question = {"qid": "q-1", "question": "Raise it?", "options": [], "mode": "blocking",
                "asked": TS, "type": "question", "config_patch": PATCH, "routine": "liverow"}
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"liverow:{TS}", "state": "waiting_user", "turn": 1,
                       "question": question})
    rows = [q for q in open_decisions(server_for(d)) if q["qid"] == "q-1"]
    assert rows[0]["mode"] == "blocking"
    assert rows[0]["config_patch"] == PATCH
