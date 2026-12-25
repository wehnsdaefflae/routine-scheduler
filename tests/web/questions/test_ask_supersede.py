"""`ask_user`'s `supersedes`: a run replaces an open decision — its own now, another routine's
when the operator accepts the replacement — so nobody is asked to decline a card by hand."""

import json

import jsonschema
import pytest

from rsched.config import ServerConfig, load_routine
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import validate_action
from rsched.engine.asks.protocol import handle_ask
from rsched.engine.budgets.ledger import Budgets
from rsched.engine.loop.run_context import RunContext
from rsched.engine.observations.render import format_observation
from rsched.messages import withdraw
from rsched.runs.transcript import Transcript
from servers import authed_client, make_test_server

TS = "20261218-024939"


def _ctx(routine_dir, home) -> RunContext:
    cfg, _problems = load_routine(routine_dir)
    assert cfg is not None
    run_dir = routine_dir / "runs" / TS
    run_dir.mkdir(parents=True)
    server = ServerConfig(routines_home=home, conversations_home=home.parent / "conversations",
                          background_home=home.parent / "background")
    return RunContext(routine=cfg, server=server, registry=None, run_ts=TS, run_dir=run_dir,
                      transcript=Transcript(run_dir / "transcript.jsonl"),
                      budgets=Budgets.from_config(cfg.budgets))


def _loop(ctx):
    class _Loop:
        pass
    loop = _Loop()
    loop.ctx, loop.dialog_qids = ctx, {}
    return loop


def _pending(routine_dir, qid, **extra):
    path = routine_dir / "questions" / "pending" / f"{qid}.json"
    atomic_write_json(path, {"qid": qid, "question": f"old card {qid}", "options": ["do it"],
                             "asked": "20261218-020004", "mode": "deferred", **extra})
    return path


def _ask(**fields) -> dict:
    return {"kind": "ask_user", "say": "replacing", "question": "the corrected card",
            "options": ["apply the right patch"], **fields}


def test_the_schema_carries_supersedes_on_a_single_ask_and_on_a_batch_entry():
    jsonschema.validate(_ask(supersedes=["q-1"]), ACTION_SCHEMA)
    jsonschema.validate({"kind": "ask_user", "say": "s", "questions": [
        {"question": "q", "supersedes": ["q-1"]}]}, ACTION_SCHEMA)
    assert validate_action(_ask(supersedes=["q-1"])) == []
    assert "ask_user: OPTIONAL — open decision qids this question REPLACES" in (
        ACTION_SCHEMA["properties"]["supersedes"]["description"])


def test_the_askers_own_card_is_withdrawn_at_filing(make_routine):
    d = make_routine(slug="optimizer")
    old = _pending(d, "q-20261218-020018-41")

    obs = handle_ask(_loop(_ctx(d, d.parent)), _ask(supersedes=["q-20261218-020018-41"]),
                     poll_s=0.01)

    assert not old.exists()
    archived = read_json(d / "questions" / "answered" / "q-20261218-020018-41.json")
    assert archived[withdraw.WITHDRAWN] is True
    assert archived[withdraw.SUPERSEDED_BY]["by"] == obs["qid"]
    assert "answered" not in archived
    new = read_json(d / "questions" / "pending" / f"{obs['qid']}.json")
    assert new["supersedes"] == ["q-20261218-020018-41"]
    assert "REPLACES q-20261218-020018-41: withdrawn now" in format_observation(obs)


def test_another_routines_card_is_named_and_left_standing(make_routine):
    asker, owner = make_routine(slug="optimizer"), make_routine(slug="improver")
    theirs = _pending(owner, "q-20261218-020004-37")

    obs = handle_ask(_loop(_ctx(asker, asker.parent)), _ask(supersedes="q-20261218-020004-37"),
                     poll_s=0.01)

    assert theirs.exists()                            # one routine never removes another's
    new = read_json(asker / "questions" / "pending" / f"{obs['qid']}.json")
    assert new["supersedes"] == ["q-20261218-020004-37"]
    text = format_observation(obs)
    assert "withdrawn when the user accepts this card" in text
    assert "do not ask them to decline it" in text


@pytest.mark.parametrize(("setup", "why"), [
    (lambda d: None, "is not an open decision"),
    (lambda d: _pending(d, "q-x", mode="blocking"), "parks a live run"),
    (lambda d: (_pending(d, "q-x"), atomic_write_json(d / "inbox" / "answer-q-x.json",
                                                      {"qid": "q-x", "text": "yes"})),
     "already answered"),
])
def test_a_target_that_cannot_be_replaced_refuses_the_ask_whole(make_routine, setup, why):
    d = make_routine(slug="optimizer")
    setup(d)

    obs = handle_ask(_loop(_ctx(d, d.parent)), _ask(supersedes=["q-x"]), poll_s=0.01)

    assert why in obs["error"]
    assert "ask_user REFUSED — no question was filed" in format_observation(obs)
    assert not [p for p in (d / "questions" / "pending").glob("*.json") if p.stem != "q-x"]


@pytest.fixture
def client(tmp_path, make_routine):
    make_routine(slug="optimizer")
    make_routine(slug="improver")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path / "routines"


def _replacement(home, *, options=("apply the right patch",)):
    _pending(home / "improver", "q-old")
    _pending(home / "optimizer", "q-new", options=list(options), supersedes=["q-old"],
             question="Please use this instead of q-old")


@pytest.mark.parametrize("body", [{"text": "apply the right patch"},
                                  {"text": "approved & applied", "config_patch_applied": True}])
def test_accepting_the_replacement_withdraws_the_card_it_names(client, body):
    c, home = client
    _replacement(home)

    assert c.post("/api/questions/q-new/answer", json=body).status_code == 200

    assert not (home / "improver" / "questions" / "pending" / "q-old.json").exists()
    archived = read_json(home / "improver" / "questions" / "answered" / "q-old.json")
    assert archived[withdraw.SUPERSEDED_BY]["by"] == "q-new"
    assert "optimizer's q-new, which the operator accepted" in (
        archived[withdraw.SUPERSEDED_BY]["reason"])
    assert not (home / "improver" / "inbox" / "answer-q-old.json").exists()   # nobody spoke


@pytest.mark.parametrize(("route", "body"), [
    ("decline", {"reason": "the original was right"}),
    ("answer", {"text": "hold on, let me think"}),
])
def test_declining_or_free_text_leaves_the_named_card_standing(client, route, body):
    c, home = client
    _replacement(home)

    assert c.post(f"/api/questions/q-new/{route}", json=body).status_code == 200

    assert (home / "improver" / "questions" / "pending" / "q-old.json").exists()


def test_a_named_card_withdrawn_since_keeps_its_own_stamp(client):
    c, home = client
    _replacement(home)
    assert c.post("/api/questions/q-old/retract", json={"reason": "moot"}).status_code == 200

    assert c.post("/api/questions/q-new/answer",
                  json={"text": "apply the right patch"}).status_code == 200

    archived = read_json(home / "improver" / "questions" / "answered" / "q-old.json")
    assert archived[withdraw.RETRACTED]["reason"] == "moot"
    assert withdraw.SUPERSEDED_BY not in archived


def test_a_named_card_already_answered_is_left_as_it_is(client):
    c, home = client
    _replacement(home)
    assert c.post("/api/questions/q-old/answer", json={"text": "do it"}).status_code == 200

    assert c.post("/api/questions/q-new/answer",
                  json={"text": "apply the right patch"}).status_code == 200

    answer = json.loads((home / "improver" / "inbox" / "answer-q-old.json").read_text())
    assert answer["text"] == "do it"
    assert not (home / "improver" / "questions" / "answered" / "q-old.json").exists()


def test_a_settled_replacement_still_names_what_it_replaced(client):
    c, home = client
    _replacement(home)
    c.post("/api/questions/q-new/answer", json={"text": "apply the right patch"})

    items = c.get("/api/questions?settled=20").json()["items"]
    new = next(q for q in items if q["qid"] == "q-new")
    old = next(q for q in items if q["qid"] == "q-old")
    assert new["supersedes"] == ["q-old"]
    assert old["withdrawn"] is True and old["superseded_by"]["by"] == "q-new"
