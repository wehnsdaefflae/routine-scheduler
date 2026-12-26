"""`PUT /api/settings/server`: the instance's runtime knobs, saved to the file and to the live server
at once. The one-click patch of the same fields is `settings/test_server_patch.py`.
"""

from __future__ import annotations

import pytest
import yaml

URL = "/api/settings/server"


def test_the_knobs_are_saved_and_live_at_once(api_client):
    """The number of concurrent runs is fixed at the start, so that one asks for a restart."""
    client, tmp = api_client
    knobs = {"sandbox": "strict", "max_concurrent_runs": 4, "registry_rescan_s": 15,
             "github_client_id": "abc123"}
    before = client.get(URL).json()
    assert (before["sandbox"], before["max_concurrent_runs"]) == ("permissive", 2)
    saved = client.put(URL, json=knobs)
    assert saved.status_code == 200, saved.text
    assert saved.json()["restart_for"] == ["max_concurrent_runs"]
    stored, live = yaml.safe_load((tmp / "config.yaml").read_text()), client.get(URL).json()
    assert {k: stored[k] for k in knobs} == {k: live[k] for k in knobs} == knobs


@pytest.mark.parametrize("bad", [{"sandbox": "bogus"}, {"max_concurrent_runs": 0},
                                 {"registry_rescan_s": 0}])
def test_a_value_the_loader_refuses_is_named_and_not_saved(api_client, bad):
    client, tmp = api_client
    before = (tmp / "config.yaml").read_bytes()
    refused = client.put(URL, json=bad)
    assert refused.status_code == 400
    assert next(iter(bad)) in refused.json()["detail"]
    assert (tmp / "config.yaml").read_bytes() == before
