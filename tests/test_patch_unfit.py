"""A stored `config_patch` the apply would refuse is SAID on the card, never offered as a button
(`web/decision_pickup.patches_unfit`, `settings/config_bridge.standing_problem`)."""

from types import SimpleNamespace

import pytest

from rsched.core.paths import atomic_write_json
from rsched.messages import patchreceipt
from rsched.readmodels.decisions import decision_pickup, decisions_window
from rsched.settings.config_bridge import standing_problem
from rsched.settings.config_values import machine_value, model_value
from servers import authed_client, make_test_server

UNFIT = decision_pickup.PATCH_UNFIT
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


def test_a_body_the_apply_model_refuses_is_named_at_filing():
    """`permissions` as a mapping passed every KEY check and 422'd on every click; the request
    model itself is the last check, so the refusal names the field."""
    why = model_value({"permissions": {"utils": ["web-fetch"]}})
    assert why.startswith("config_patch permissions")
    assert model_value({"permissions": ["util-authoring"]}) == ""


def test_a_conversation_body_is_judged_by_the_conversation_model():
    """A conversation's own patch is applied by ITS route, so a routine-only field is refused
    there and a conversation-only one passes."""
    assert model_value({"title": "x"}, conversation=True) == ""
    assert model_value({"title": "x"}) != ""


def test_an_unknown_machine_is_refused_and_the_catalog_named():
    why = machine_value(CATALOG, {"machines": ["feeld-host"]})
    assert "'feeld-host'" in why and "box" in why
    assert machine_value(CATALOG, {"machines": ["box"]}) == ""


def test_the_standing_check_takes_what_the_apply_takes():
    assert standing_problem(CATALOG, {"budgets": {"max_turns": 90}, "machines": ["box"]}) == ""
    assert standing_problem(CATALOG, {"server": {"decision_model": "jev"}}) == ""


def test_a_stored_patch_the_apply_would_refuse_is_stamped_with_why(client):
    """An unruled card filed before the checks existed keeps its row in the Unapplied band
    (dismiss stays the exit) but carries the reason, so the card renders read-only."""
    c, tmp = client
    _answered(tmp, "q-bad", {"permissions": {"utils": ["web-fetch"]}})
    _answered(tmp, "q-floor", {"capabilities": {"write_util": True}})
    _answered(tmp, "q-ok", {"budgets": {"max_turns": 90}})
    rows = _rows(c)
    assert "permissions" in rows["q-bad"][UNFIT]
    assert "write_util" in rows["q-floor"][UNFIT], "a floored-away key reads as success: unfit"
    assert UNFIT not in rows["q-ok"]
    assert patchreceipt.unruled(rows["q-bad"]), "still waits on a ruling — dismiss"


def test_a_ruled_patch_is_never_judged(client):
    """Applied or dismissed, the card offers no apply, so there is nothing to warn about."""
    c, tmp = client
    bad = {"permissions": {"utils": ["web-fetch"]}}
    _answered(tmp, "q-gone", bad, **{patchreceipt.DISMISSED: True})
    _answered(tmp, "q-done", bad, **{patchreceipt.APPLIED: True})
    rows = _rows(c)
    assert UNFIT not in rows["q-gone"] and UNFIT not in rows["q-done"]


def test_a_settled_row_keeps_its_target_gone_stamp(client):
    """The settled projection used to cut `config_target_gone`, so an old card for a deleted
    routine offered an apply that could only 404."""
    c, tmp = client
    _answered(tmp, "q-dead", {"budgets": {"max_turns": 90}}, config_target="deleted-routine")
    row = _rows(c)["q-dead"]
    assert row[decision_pickup.TARGET_GONE] is True
    assert UNFIT not in row, "a gone target is its own reason"
    assert {decision_pickup.TARGET_GONE, UNFIT} <= decisions_window.SETTLED_FIELDS
