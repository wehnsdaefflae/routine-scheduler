"""A proposed config change that the apply would refuse is said on its card, never offered as a button:
judged when the page is read, by the check the filing makes."""

import asyncio
from types import SimpleNamespace

import pytest

from rsched.core.paths import atomic_write_json
from rsched.messages import patchreceipt
from rsched.readmodels.decisions import prospects, window
from rsched.settings.config_bridge import standing_problem
from rsched.settings.config_values import machine_value, model_value
from rsched.web.live import streams
from servers import authed_client, make_test_server

UNFIT = prospects.PATCH_UNFIT

CATALOG = SimpleNamespace(models={}, decision_models={}, machines={"box": object()})


@pytest.fixture
def client(tmp_path, make_routine):
    make_routine(slug="alpha")
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


def _answered(tmp, qid, patch, **extra):
    """An answered, settled record whose `config_patch` nobody has ruled on."""
    atomic_write_json(tmp / "routines" / "alpha" / "questions" / "answered" / f"{qid}.json",
                      {"qid": qid, "question": f"Patch {qid}?", "asked": "20261001",
                       "mode": "deferred", "answered": True, "answer": "yes",
                       "consumed": "20261002-000000", "config_patch": patch,
                       patchreceipt.APPLIED: False, **extra})


def _rows(c):
    r = c.get("/api/questions", params={"settled": 50})
    assert r.status_code == 200, r.text
    return {q["qid"]: q for q in r.json()["items"]}


def test_a_body_the_apply_refuses_is_refused_with_its_field_named():
    """Every key may be known and its shape still wrong."""
    why = model_value({"permissions": {"utils": ["web-fetch"]}})
    assert why.startswith("config_patch permissions")
    assert model_value({"permissions": ["util-authoring"]}) == ""


def test_a_conversation_body_is_judged_by_the_conversation_model():
    """Its own route applies it, so a field only one of the two has is judged by whose it is."""
    assert model_value({"title": "x"}, conversation=True) == ""
    assert model_value({"title": "x"}) != ""


def test_an_unknown_machine_is_refused_and_the_catalog_named():
    """With what the catalog holds."""
    why = machine_value(CATALOG, {"machines": ["gone-host"]})
    assert "'gone-host'" in why and "box" in why
    assert machine_value(CATALOG, {"machines": ["box"]}) == ""


def test_the_standing_check_takes_what_the_apply_takes():
    """A change of the server's settings included."""
    assert standing_problem(CATALOG, {"budgets": {"max_turns": 90}, "machines": ["box"]}) == ""
    assert standing_problem(CATALOG, {"server": {"decision_model": "jev"}}) == ""


def test_a_stored_patch_the_apply_would_refuse_is_stamped_with_why(client):
    """A card nobody has ruled on keeps its row, since dismissing it is still open. A key the floor
    drops would read as a success, so it is unfit too."""
    c, tmp = client
    _answered(tmp, "q-bad", {"permissions": {"utils": ["web-fetch"]}})
    _answered(tmp, "q-floor", {"capabilities": {"write_util": True}})
    _answered(tmp, "q-machine", {"machines": ["gone-host"]})
    _answered(tmp, "q-ok", {"budgets": {"max_turns": 90}})
    rows = _rows(c)
    assert "permissions" in rows["q-bad"][UNFIT]
    assert "write_util" in rows["q-floor"][UNFIT]
    assert "gone-host" in rows["q-machine"][UNFIT]
    assert UNFIT not in rows["q-ok"]
    assert patchreceipt.unruled(rows["q-bad"])


def test_a_ruled_patch_is_never_judged(client):
    """Applied or dismissed, its card offers nothing to warn about."""
    c, tmp = client
    bad = {"permissions": {"utils": ["web-fetch"]}}
    _answered(tmp, "q-gone", bad, **{patchreceipt.DISMISSED: True})
    _answered(tmp, "q-done", bad, **{patchreceipt.APPLIED: True})
    rows = _rows(c)
    assert UNFIT not in rows["q-gone"] and UNFIT not in rows["q-done"]


def test_a_settled_change_for_a_deleted_routine_says_the_target_is_gone(client):
    """Its apply could only fail; that is a reason of its own, and it survives the cut to a settled
    row's fields."""
    c, tmp = client
    _answered(tmp, "q-dead", {"budgets": {"max_turns": 90}}, config_target="deleted-routine")
    row = _rows(c)["q-dead"]
    assert row[prospects.TARGET_GONE] is True
    assert UNFIT not in row
    assert {prospects.TARGET_GONE, UNFIT} <= window.SETTLED_FIELDS


def test_the_question_a_live_run_waits_on_carries_the_stamps_of_its_card(client):
    """The run's own page offers the change too, from its detail read and from every state event."""
    c, tmp = client
    asked = {"qid": "q-live", "question": "Raise it?", "mode": "blocking",
             "config_patch": {"budgets": {"max_turns": 90}}, "config_target": "deleted-routine"}
    run = tmp / "routines" / "alpha" / "runs" / "20261001-000000"
    atomic_write_json(run / "status.json", {"run_id": "alpha:20261001-000000",
                                            "state": "waiting_user", "turn": 1, "question": asked})
    (run / "transcript.jsonl").write_text("", encoding="utf-8")
    detail = c.get("/api/runs/alpha:20261001-000000").json()
    assert detail["question"] == {**asked, prospects.TARGET_GONE: True}

    async def first_state() -> dict:
        tail = streams.traced_run_stream(run, 0, c.app.state.server)
        try:
            return (await anext(tail))["data"]
        finally:
            await tail.aclose()

    assert asyncio.run(first_state())["question"] == detail["question"]
    assert prospects.fitness(c.app.state.server, None) is None
