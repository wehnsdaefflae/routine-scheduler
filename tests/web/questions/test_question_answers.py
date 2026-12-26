"""The Decisions page's own acts on an open question: answer it, snooze it, put it off to the next
run. What each files, what the list then shows, and that none of them starts a run by itself.
Which access decisions write config is `questions/test_access_decision_writes.py`.
"""

from __future__ import annotations

import asyncio
import threading

import pytest

from decision_builders import access_request, pending_question
from helpers import routine_yaml
from rsched.core.paths import read_json
from rsched.daemon import events
from rsched.web.questions import records
from run_builders import mk_run
from scripted_run import library_permission

TS = "20260708-110000"


@pytest.fixture
def asker(api_client, make_routine):
    """(client, the routine's dir) of the one routine `apir`."""
    client, _ = api_client
    return client, make_routine(slug="apir")


def _answer(client, qid: str, **body):
    return client.post(f"/api/questions/{qid}/answer", json=body)


def _listed(client) -> dict[str, dict]:
    """The page's rows by qid; a question listed twice fails here."""
    items = client.get("/api/questions").json()["items"]
    rows = {q["qid"]: q for q in items}
    assert len(rows) == len(items)
    return rows


def _filed(d, qid: str) -> dict:
    return read_json(d / "inbox" / f"answer-{qid}.json")


def _blocking(d, qid: str) -> None:
    """A run parked on `qid`, as the engine leaves it: in its status and as a pending record."""
    mk_run(d, TS, "waiting_user", question={"qid": qid, "question": "Now?", "options": []})
    pending_question(d, qid, asked=TS, mode="blocking")


def test_the_page_lists_blocking_and_deferred_questions_once_each(asker):
    """A live blocking question stands in the run's status and in a record of its own."""
    client, d = asker
    _blocking(d, "q-now")
    pending_question(d, "q-later")
    rows = _listed(client)
    assert set(rows) == {"q-now", "q-later"}
    assert (rows["q-now"]["mode"], rows["q-now"]["run_state"]) == ("blocking", "waiting_user")
    assert rows["q-now"]["asked"] == TS


def test_a_deferred_question_links_to_its_run_while_that_exists(asker):
    client, d = asker
    mk_run(d, TS, "finished")
    pending_question(d, "q-linked", asked=TS)
    pending_question(d, "q-orphan", asked="20200101-000000")
    rows = _listed(client)
    assert (rows["q-linked"]["run_id"], rows["q-linked"]["run_state"]) == (f"apir:{TS}", "finished")
    assert "run_id" not in rows["q-orphan"]


def test_an_answered_question_is_settled_on_every_later_read(asker):
    """Its record stays until the next run consumes the answer, and may not come back as open."""
    client, d = asker
    pending_question(d, "q-1", options=["blue"])
    r = _answer(client, "q-1", text="blue")
    assert r.status_code == 200, r.text
    assert not [k for k in r.json() if k.startswith("config_patch")]
    assert _filed(d, "q-1")["text"] == "blue"
    row = _listed(client)["q-1"]
    assert (row["answered"], row["answer"]) == (True, "blue")
    assert list((d / "inbox").glob("msg-*.json")) == []
    assert _answer(client, "q-unknown", text="x").status_code == 404


def test_answering_a_card_with_a_patch_says_the_patch_was_not_applied(asker):
    """Only `approve & apply` applies it. An option may read "yes, apply the patch", so the answer
    and the record the run reads both say what became of it."""
    client, d = asker
    pending_question(d, "q-1", options=["yes: raise it", "no: leave it"],
                     config_patch={"budgets": {"max_turns": 120}})
    body = _answer(client, "q-1", text="yes: raise it").json()
    assert (body["config_patch_applied"], body["config_patch_target"]) == (False, "apir")
    assert "approve & apply" in body["config_patch_note"]
    filed = _filed(d, "q-1")
    assert (filed["text"], filed["config_patch_applied"]) == ("yes: raise it", False)


def test_only_run_now_starts_a_run_and_never_a_second_one(asker, monkeypatch):
    """An answer waits for the next scheduled run; `run_now` is the operator's own click. A run
    already going reads the answer at its next turn."""
    client, d = asker
    fired = []
    runner = client.app.state.runner

    async def fire(cfg, *, reason="schedule", brief=""):
        fired.append((cfg.slug, reason))
        return f"{cfg.slug}:{TS}"

    monkeypatch.setattr(runner, "fire", fire)
    for qid in ("q-1", "q-2", "q-3"):
        pending_question(d, qid)
    assert "run_id" not in _answer(client, "q-1", text="later").json()
    assert fired == []
    assert _answer(client, "q-2", text="do it", run_now=True).json()["run_id"] == f"apir:{TS}"
    assert fired == [("apir", "manual")]
    assert _filed(d, "q-2")["text"] == "do it"
    monkeypatch.setattr(runner, "is_active", lambda *key: key == ("routines", "apir"))
    r = _answer(client, "q-3", text="now", run_now=True)
    assert r.status_code == 200 and "run_id" not in r.json()
    assert len(fired) == 1
    assert _filed(d, "q-3")["text"] == "now"


def test_a_snooze_hides_a_deferred_question_until_it_is_cleared(asker):
    client, d = asker
    record = pending_question(d, "q-1")
    until = client.post("/api/questions/q-1/snooze", json={"minutes": 60}).json()["snoozed_until"]
    assert until and read_json(record)["snoozed_until"] == until
    assert _listed(client)["q-1"]["snoozed"] is True
    assert client.post("/api/questions/q-1/snooze", json={"minutes": 0}).status_code == 200
    assert "snoozed_until" not in read_json(record)
    assert not _listed(client)["q-1"].get("snoozed")


def test_a_question_a_run_waits_on_is_deferred_and_never_snoozed(asker):
    """The marker is what the engine's wait consumes. An act already queued wins over a later
    click, and what no run waits on has nothing to defer."""
    client, d = asker
    _blocking(d, "q-now")
    assert client.post("/api/questions/q-now/snooze", json={"minutes": 60}).status_code == 400
    assert client.post("/api/questions/q-now/defer").status_code == 200
    marker = _filed(d, "q-now")
    assert marker["defer"] is True and "text" not in marker
    assert client.post("/api/questions/q-now/defer").status_code == 409
    pending_question(d, "q-later")
    assert client.post("/api/questions/q-later/defer").status_code == 400


def test_answering_does_not_hold_the_event_loop(asker, monkeypatch):
    """Finding the record walks every home and a forever-decision waits for the repo's lock; on
    the loop, every stream and the scheduler would wait with it."""
    client, d = asker
    pending_question(d, "q-1")
    entered, release = threading.Event(), threading.Event()
    find = records.find_question

    def held_find(server, qid):
        entered.set()
        release.wait(10)
        return find(server, qid)

    monkeypatch.setattr(records, "find_question", held_find)
    got = {}
    answering = threading.Thread(target=lambda: got.update(answer=_answer(client, "q-1",
                                                                          text="yes")))
    # `/api/llm-tasks` is an async route, so it runs on the loop
    probing = threading.Thread(target=lambda: got.update(probe=client.get("/api/llm-tasks")))
    answering.start()
    try:
        assert entered.wait(10)
        probing.start()
        probing.join(5)
        loop_was_free = not probing.is_alive()
    finally:
        release.set()
        answering.join(10)
    probing.join(10)
    assert loop_was_free
    assert got["probe"].status_code == got["answer"].status_code == 200


def test_every_act_on_a_question_is_published_on_the_loop(asker, monkeypatch):
    """The bus is made of asyncio queues: a put from a worker thread wakes no sleeping loop, so
    an open page would hear of the change only when something else woke it."""
    client, d = asker
    pending_question(d, "q-1")
    where = []
    deliver = events._deliver

    def noted(queue, event):
        if event.get("event") == "question_answered":
            where.append(threading.get_ident())
        deliver(queue, event)

    monkeypatch.setattr(events, "_deliver", noted)

    async def subscribe():
        subscription = client.app.state.bus.subscribe()
        subscription.__enter__()
        return subscription, threading.get_ident()

    subscription, loop_thread = client.portal.call(subscribe)
    try:
        for act, body in (("snooze", {"minutes": 5}), ("answer", {"text": "fine"}),
                          ("revise", {"text": "finer"})):
            before = len(where)
            assert client.post(f"/api/questions/q-1/{act}", json=body).status_code == 200
            client.portal.call(asyncio.sleep, 0.05)
            assert len(where) > before, act
    finally:
        client.portal.call(asyncio.sleep, 0)
        subscription.__exit__(None, None, None)
    assert set(where) == {loop_thread}


@pytest.mark.parametrize(("decision", "said"), [("allow_forever", "allowed permanently"),
                                                ("allow_once", "ONE action")])
def test_an_access_decision_tells_the_run_how_far_it_reaches(asker, decision, said):
    client, d = asker
    access_request(d, "secret:FOO_KEY")
    assert _answer(client, "q-1", decision=decision).status_code == 200
    assert said in _filed(d, "q-1")["text"]


def test_a_util_denied_for_good_is_a_refusal_and_no_capability(asker):
    client, d = asker
    access_request(d, "util:discord")
    assert _answer(client, "q-1", decision="deny_forever").status_code == 200
    raw = routine_yaml(d)
    assert raw["grants"] == {"util:discord": False}
    assert not (raw.get("capabilities") or {}).get("utils")


def test_a_util_allowed_for_good_brings_its_permission_and_none_of_its_siblings(asker):
    """The covering document lists every messenger; one click may not hand out all of them."""
    client, d = asker
    library_permission(client.app.state.server, "messaging",
                       "requires:\n  utils: [discord, signal]")
    access_request(d, "util:discord")
    assert _answer(client, "q-1", decision="allow_forever").status_code == 200
    raw = routine_yaml(d)
    assert "messaging" in raw["permissions"]
    assert raw["capabilities"]["utils"] == ["discord"]


def test_a_typed_decision_belongs_to_an_access_request_and_is_a_known_one(asker):
    client, d = asker
    pending_question(d, "q-plain")
    access_request(d, "secret:X_KEY")
    assert _answer(client, "q-plain", decision="allow_now").status_code == 400
    assert _answer(client, "q-1", decision="maybe").status_code == 400
    assert not list((d / "inbox").glob("answer-*"))


def test_the_answer_to_a_report_reaches_the_routine_that_owes_the_work(asker, make_routine):
    """The answer settles the asker's record, but another routine acts on it. One report keeps one
    message there, whatever the operator changes his mind to."""
    client, d = asker
    owner = make_routine(slug="owner-routine")
    pending_question(d, "q-1", options=["me", "self-audit"], type="report", report="R77",
                     report_target="owner-routine")
    for choice in ("me", "self-audit"):
        assert _answer(client, "q-1", text=choice).status_code == 200
        assert _filed(d, "q-1")["text"] == choice
        assert [p.name for p in (owner / "inbox").glob("msg-*")] == ["msg-decision-R77.json"]
        relayed = read_json(owner / "inbox" / "msg-decision-R77.json")["text"]
        assert all(word in relayed for word in ("R77", choice, "apir"))


def test_a_report_whose_owner_is_gone_is_answered_all_the_same(asker):
    client, d = asker
    pending_question(d, "q-1", options=["a", "b"], type="report", report="R78",
                     report_target="long-gone")
    assert _answer(client, "q-1", text="a").status_code == 200
    assert _filed(d, "q-1")["text"] == "a"
