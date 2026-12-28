"""`/api/settings/machine`: the operator reads and changes the virtual machine's settings, and
nobody else does.
"""

from __future__ import annotations

import json

import pytest
import yaml

URL = "/api/settings/machine"
DEFAULTS = {"machine_network": {"mode": "allow", "entries": []}, "machine_memory_mb": 4096,
            "machine_idle_suspend_min": 5, "machine_max_screens": 3, "machine_fresh_boot_h": 24}


def test_a_save_changes_only_what_it_names_and_is_live_at_once(api_client):
    client, tmp = api_client
    assert client.get(URL).json() == DEFAULTS
    rule = {"mode": "block", "entries": ["Example.org", "192.0.2.0/24"]}
    saved = client.put(URL, json={"machine_network": rule, "machine_max_screens": 5})
    assert saved.status_code == 200, saved.text
    kept = {"mode": "block", "entries": ["example.org", "192.0.2.0/24"]}
    now = {**DEFAULTS, "machine_network": kept, "machine_max_screens": 5}
    assert saved.json() == {"ok": True, "settings": now,
                            "updated": ["machine_network", "machine_max_screens"]}
    assert client.get(URL).json() == now
    stored = yaml.safe_load((tmp / "config.yaml").read_text())
    assert stored["machine_network"] == kept and "machine_memory_mb" not in stored


@pytest.mark.parametrize(("bad", "named"), [
    ({"machine_network": {"mode": "allow", "entries": ["example.org", "192.0.2.300"]}},
     "'192.0.2.300'"),
    ({"machine_network": {"entries": ["example.org"]}}, "machine_network.mode"),
    ({"machine_memory_mb": 8192, "machine_max_screens": 0}, "machine_max_screens")])
def test_a_refused_value_is_named_and_nothing_is_saved(api_client, bad, named):
    client, tmp = api_client
    before = (tmp / "config.yaml").read_bytes()
    refused = client.put(URL, json=bad)
    assert refused.status_code == 400 and named in refused.json()["detail"]
    assert (tmp / "config.yaml").read_bytes() == before
    assert client.get(URL).json() == DEFAULTS


def test_a_field_that_is_none_of_the_machines_is_refused(api_client):
    client, _ = api_client
    assert client.put(URL, json={"sandbox": "off"}).status_code == 422


def test_a_save_reaches_the_broker_at_once(api_client, monkeypatch):
    """What the operator closes is closed now, not at the daemon's next pass."""
    client, tmp = api_client
    control = tmp / "control"
    control.mkdir()
    monkeypatch.setenv("MACHINE_CONTROL", str(control))
    rule = {"mode": "block", "entries": ["192.0.2.0/24"]}
    assert client.put(URL, json={"machine_network": rule}).status_code == 200
    assert json.loads((control / "settings.json").read_text())["network"] == rule


def test_a_null_is_refused_and_never_answered_with_ok(api_client):
    """The read answers null for a rule that cannot be read. Sent back, it would leave the broken
    rule in place under an `ok`."""
    client, tmp = api_client
    before = (tmp / "config.yaml").read_bytes()
    refused = client.put(URL, json={"machine_network": None, "machine_max_screens": 5})
    assert refused.status_code == 400 and "machine_network" in refused.json()["detail"]
    assert (tmp / "config.yaml").read_bytes() == before
