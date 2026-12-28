"""`/api/settings/machine/network`: a rule is judged while it is typed, saved whole or not at all,
and one that cannot be read is served so that it can be corrected."""

from __future__ import annotations

import json

import pytest
import yaml

from rsched.config import load_server_config
from servers import authed_client, make_test_server

URL = "/api/settings/machine/network"
ENDPOINTS = {
    "openrouter": {"kind": "openai", "base_url": "https://models.example.org/v1"},
    "gateway": {"kind": "openai", "base_url": "http://192.0.2.10:4000/v1", "gateway": "g"},
    "gateway-two": {"kind": "openai", "base_url": "http://192.0.2.10:4000/v2", "gateway": "g"},
    "local": {"kind": "openai", "base_url": "http://127.0.0.1:1/v1"}}


@pytest.fixture
def client(tmp_path):
    server = make_test_server(tmp_path, endpoints=ENDPOINTS, gateways={"g": {}}, models={},
                              system_model="")
    with authed_client(server) as c:
        yield c


def _check(client, mode: str, *entries: str) -> dict:
    answer = client.post(f"{URL}/check", json={"mode": mode, "entries": list(entries)})
    assert answer.status_code == 200, answer.text
    return answer.json()


def _verdicts(answer: dict) -> dict:
    return {g["name"]: g["verdict"] for g in answer["reach"]["gateways"]}


def test_the_rule_of_a_new_instance_reaches_nothing_and_says_so(client):
    now = client.get(URL).json()
    assert (now["mode"], now["entries"], now["problem"]) == ("allow", [], "")
    assert now["reach"]["nothing"] and not now["reach"]["everything"]


def test_each_entry_is_judged_on_its_own(client):
    """A bad row says why and the others keep their verdict; nothing is saved by asking."""
    before = client.get(URL).json()
    rows = _check(client, "allow", "Example.org ", "192.0.2.300", "192.0.2.0/24", "example.org",
                  "2001:db8::1", "", "127.0.0.1")["entries"]
    assert [(r["entry"], r["kind"]) for r in rows] == [
        ("example.org", "host"), ("", ""), ("192.0.2.0/24", "range"), ("", ""),
        ("2001:db8::1", "address"), ("", ""), ("127.0.0.1", "address")]
    assert "'192.0.2.300'" in rows[1]["why"] and "listed already" in rows[3]["why"]
    assert rows[5]["why"] and "IPv6" in rows[4]["warning"] and "itself" in rows[6]["warning"]
    assert client.get(URL).json() == before


@pytest.mark.parametrize(("mode", "entries", "nothing", "everything"), [
    ("allow", [], True, False), ("allow", ["2001:db8::1"], True, False),
    ("allow", ["localhost", "127.0.0.0/8"], True, False), ("block", ["127.0.0.1"], False, True),
    ("allow", ["0.0.0.0/0"], False, True), ("allow", ["example.org"], False, False),
    ("block", [], False, True), ("block", ["0.0.0.0/0"], True, False),
    ("block", ["example.org"], False, False)])
def test_the_two_extremes_are_recognised(client, mode, entries, nothing, everything):
    found = _check(client, mode, *entries)["reach"]
    assert (found["nothing"], found["everything"]) == (nothing, everything)


def test_a_draft_that_cannot_be_saved_has_no_preview(client):
    assert _check(client, "allow", "192.0.2.300")["reach"] is None
    assert _check(client, "", "example.org")["ok"] is False


def test_the_model_gateways_are_offered_once_each_and_judged(client):
    """A gateway by address is decided by ranges; one by name is undecided beside them, because its
    address is the broker's to look up."""
    offered = client.get(URL).json()["gateways"]
    assert [(g["name"], g["entry"]) for g in offered] == [
        ("gateway", "192.0.2.10"), ("local", "127.0.0.1"), ("openrouter", "models.example.org")]
    assert _verdicts(_check(client, "allow", "192.0.2.0/24")) == {
        "gateway": "reachable", "local": "unreachable", "openrouter": "undecided"}
    assert _verdicts(_check(client, "block", "models.example.org")) == {
        "gateway": "undecided", "local": "unreachable", "openrouter": "unreachable"}
    assert _verdicts(_check(client, "allow")) == {
        "gateway": "unreachable", "local": "unreachable", "openrouter": "unreachable"}


def test_a_save_replaces_the_rule_and_keeps_the_notes(client, tmp_path):
    sent = {"mode": "block", "entries": [{"entry": "Example.org", "note": " the shop "},
                                         {"entry": "192.0.2.0/24"}]}
    saved = client.put(URL, json=sent)
    assert saved.status_code == 200, saved.text
    now = client.get(URL).json()
    assert [(r["entry"], r["note"]) for r in now["entries"]] == [
        ("example.org", "the shop"), ("192.0.2.0/24", "")]
    stored = yaml.safe_load((tmp_path / "config.yaml").read_text())["machine_network"]
    assert stored == {"mode": "block", "entries": ["example.org", "192.0.2.0/24"]}
    client.put(URL, json={"mode": "block", "entries": [{"entry": "192.0.2.0/24"}]})
    client.put(URL, json={"mode": "block", "entries": [{"entry": "example.org"}]})
    assert client.get(URL).json()["entries"][0]["note"] == "", "a removed entry's note went too"


def test_a_save_reaches_the_broker_at_once(client, tmp_path, monkeypatch):
    """What the operator closes is closed now, not at the daemon's next pass."""
    control = tmp_path / "control"
    control.mkdir()
    monkeypatch.setenv("MACHINE_CONTROL", str(control))
    assert client.put(URL, json={"mode": "block",
                                 "entries": [{"entry": "192.0.2.0/24"}]}).status_code == 200
    assert json.loads((control / "settings.json").read_text())["network"] == {
        "mode": "block", "entries": ["192.0.2.0/24"]}


def test_a_save_with_a_bad_entry_saves_nothing(client, tmp_path):
    before = (tmp_path / "config.yaml").read_bytes()
    refused = client.put(URL, json={"mode": "allow", "entries": [{"entry": "example.org"},
                                                                 {"entry": "http://x"}]})
    assert refused.status_code == 400 and "http://x" in refused.json()["detail"]
    assert client.put(URL, json={"mode": "", "entries": []}).status_code == 422
    assert (tmp_path / "config.yaml").read_bytes() == before


@pytest.mark.parametrize(("broken", "mode", "entries"), [
    ({"mode": "allow", "entries": ["example.org", "192.0.2.300"]}, "allow",
     ["example.org", "192.0.2.300"]),
    ({"entries": ["example.org"]}, "", ["example.org"]),
    ("open", "", [])])
def test_a_rule_that_cannot_be_read_is_shown_and_repaired(tmp_path, broken, mode, entries):
    make_test_server(tmp_path)
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()),
                                    "machine_network": broken}))
    server, problems = load_server_config(path)
    assert server.machine_network is None and problems
    with authed_client(server) as client:
        now = client.get(URL).json()
        assert now["problem"] and now["reach"] is None and now["mode"] == mode
        assert [r["text"] for r in now["entries"]] == entries
        fixed = client.put(URL, json={"mode": "allow", "entries": [{"entry": "example.org"}]})
        assert fixed.status_code == 200 and fixed.json()["problem"] == ""
        assert client.get("/api/settings/machine").json()["machine_network"] == {
            "mode": "allow", "entries": ["example.org"]}
