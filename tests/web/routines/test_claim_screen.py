"""The claim screen on the routine page: its setting, and what the measurement says now."""

from __future__ import annotations

import pytest

from helpers import routine_yaml
from rsched.config import load_routine
from rsched.core.paths import append_jsonl
from rsched.measures.decision_shadow import MIN_PAIRS, SHADOW_FILE, WINDOW

URL = "/api/routines/apir/claim-screen"


@pytest.fixture
def routine(api_client, make_routine):
    client, _ = api_client
    return client, make_routine(slug="apir")


def test_the_setting_is_off_until_a_person_switches_it_on(routine):
    client, d = routine
    assert load_routine(d)[0].screen_claims is False
    r = client.patch("/api/routines/apir", json={"screen_claims": True})
    assert r.status_code == 200 and r.json()["updated"] == ["screen_claims"]
    assert routine_yaml(d)["screen_claims"] is True
    assert load_routine(d)[0].screen_claims is True
    assert client.get("/api/routines/apir/settings").json()["fields"]["screen_claims"] is True


def test_the_measurement_is_served_as_it_stands(routine):
    client, d = routine
    empty = {"decision_model": "", "readable": True, "agreed": 0, "compared": 0,
             "needed": MIN_PAIRS, "window": WINDOW, "admits": False}
    assert client.get(URL).json() == empty
    append_jsonl(d.parent / ".control" / SHADOW_FILE,
                 *[{"site": "finish", "routine": "apir", "agree": True}] * MIN_PAIRS)
    assert client.get(URL).json() == {**empty, "agreed": MIN_PAIRS, "compared": MIN_PAIRS,
                                      "admits": True}


@pytest.mark.parametrize(("catalog", "default", "served"), [
    ({"jev": object()}, "jev", "jev"), ({"jev": object()}, "gone", ""), ({}, "jev", "")],
    ids=["configured", "not-in-the-catalog", "no-catalog"])
def test_it_names_the_decision_model_that_would_answer(routine, monkeypatch, catalog, default,
                                                       served):
    """Without one no claim is ever screened, whatever the pairs say."""
    client, _ = routine
    server = client.app.state.server
    monkeypatch.setattr(server, "decision_models", catalog)
    monkeypatch.setattr(server, "decision_model", default)
    assert client.get(URL).json()["decision_model"] == served


def test_an_unknown_routine_is_a_404(routine):
    assert routine[0].get("/api/routines/nobody/claim-screen").status_code == 404
