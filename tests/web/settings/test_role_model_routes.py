"""The four role-model routes of the settings page: each points one role at a catalog model, on disk
and on the live server at once.
"""

from __future__ import annotations

import pytest
import yaml

#: route: (the config key of the model, the key of its effort)
ROUTES = {
    "system-model": ("system_model", "system_effort"),
    "tool-call-model": ("system_tool_call_model", "system_tool_call_effort"),
    "uncensored-model": ("system_uncensored_model", "system_uncensored_effort"),
    "compaction-model": ("compaction_model", "compaction_effort"),
}


@pytest.mark.parametrize("route", ROUTES)
def test_a_save_points_its_own_role_and_no_other(api_client, route):
    """Every request and tick reads the live server, and a restart reads the file."""
    client, tmp = api_client
    model, effort = ROUTES[route]
    others = {k for pair in ROUTES.values() for k in pair} - {model, effort}
    config = tmp / "config.yaml"
    before = yaml.safe_load(config.read_text())
    saved = client.put(f"/api/settings/{route}", json={"name": "m", "effort": "low"})
    assert saved.status_code == 200, saved.text
    assert (saved.json()[model], saved.json()[effort]) == ("m", "low")
    after = yaml.safe_load(config.read_text())
    assert (after[model], after[effort]) == ("m", "low")
    assert {k: after.get(k) for k in others} == {k: before.get(k) for k in others}
    served = client.get("/api/settings/models").json()
    assert (served[model], served[effort]) == ("m", "low")


@pytest.mark.parametrize("route", ROUTES)
def test_a_model_or_an_effort_that_does_not_exist_is_refused_untouched(api_client, route):
    client, tmp = api_client
    before = (tmp / "config.yaml").read_bytes()
    for body in ({"name": "ghost"}, {"name": "m", "effort": "screaming"}):
        assert client.put(f"/api/settings/{route}", json=body).status_code == 400
    assert (tmp / "config.yaml").read_bytes() == before


@pytest.mark.parametrize("route", [r for r in ROUTES if r != "system-model"])
def test_a_blank_name_clears_the_role_and_the_effort_that_belonged_to_it(api_client, route):
    client, tmp = api_client
    model, effort = ROUTES[route]
    client.put(f"/api/settings/{route}", json={"name": "m", "effort": "low"})
    cleared = client.put(f"/api/settings/{route}", json={"name": "", "effort": "low"})
    assert cleared.status_code == 200, cleared.text
    assert (cleared.json()[model], cleared.json()[effort]) == (None, None)
    assert not yaml.safe_load((tmp / "config.yaml").read_text()).get(effort)


def test_the_system_model_cannot_be_cleared(api_client):
    """Nothing the scheduler does for itself can run without it."""
    client, _tmp = api_client
    assert client.put("/api/settings/system-model", json={"name": ""}).status_code == 400
