"""Binding ONE library rule to MANY routines in one operator act: the preview, the confirmation
it owes, and what the bind writes per routine.

A new rule binds nobody, and reaching 33 routines one config card at a time is a shape nobody
clicks through — so the rule the operator asked for reaches no run at all (R4384).
"""

from __future__ import annotations

import pytest
import yaml
from servers import LIBRARY_SEED

from rsched.utils import library


@pytest.fixture
def bindable(api_client, make_routine):
    """(client, the slug of a real library rule). Two routines exist: `alpha` and `beta`."""
    client, _tmp = api_client
    home = client.app.state.server.libraries_home
    library.ensure_library(home)
    source = min((LIBRARY_SEED / "rules").glob("*.md"))
    assert client.put(f"/api/library/rules/{source.stem}",
                      json={"content": source.read_text(encoding="utf-8")}).status_code == 200
    make_routine(slug="alpha")
    make_routine(slug="beta")
    return client, source.stem


def _held(client, slug: str) -> list[str]:
    home = client.app.state.server.routines_home
    raw = yaml.safe_load((home / slug / "routine.yaml").read_text(encoding="utf-8"))
    return list(raw.get("rules") or [])


def test_the_preview_says_who_would_gain_the_rule_and_writes_nothing(bindable):
    client, rule = bindable
    out = client.post(f"/api/library/rules/{rule}/bind/preview",
                      json={"slugs": ["alpha", "beta"]}).json()
    assert out["gaining"] == ["alpha", "beta"]
    assert out["already"] == [] and out["unknown"] == [] and out["digest"]
    assert _held(client, "alpha") == [] and _held(client, "beta") == []


def test_one_act_binds_the_rule_to_every_named_routine(bindable):
    """The whole point: 33 routines cost one confirmation, not 33 cards."""
    client, rule = bindable
    digest = client.post(f"/api/library/rules/{rule}/bind/preview",
                         json={"slugs": ["alpha", "beta"]}).json()["digest"]
    out = client.post(f"/api/library/rules/{rule}/bind",
                      json={"slugs": ["alpha", "beta"], "impact_digest": digest})
    assert out.status_code == 200, out.text
    assert out.json()["bound"] == ["alpha", "beta"]
    assert _held(client, "alpha") == [rule] and _held(client, "beta") == [rule]


def test_a_bind_the_operator_has_not_seen_the_preview_of_is_refused(bindable):
    """The confirmation is of the act he was SHOWN: a fleet that moved in between re-prompts."""
    client, rule = bindable
    refused = client.post(f"/api/library/rules/{rule}/bind",
                          json={"slugs": ["alpha", "beta"]})
    assert refused.status_code == 409
    assert "alpha, beta" in refused.json()["detail"]
    assert _held(client, "alpha") == []
    stale = client.post(f"/api/library/rules/{rule}/bind",
                        json={"slugs": ["alpha", "beta"], "impact_digest": "0" * 16})
    assert stale.status_code == 409 and _held(client, "alpha") == []


def test_binding_what_a_routine_already_holds_is_a_no_op_not_an_error(bindable):
    """Re-running the same bind must be safe: the operator's second click costs nothing."""
    client, rule = bindable
    first = client.post(f"/api/library/rules/{rule}/bind/preview", json={"slugs": ["alpha"]})
    client.post(f"/api/library/rules/{rule}/bind",
                json={"slugs": ["alpha"], "impact_digest": first.json()["digest"]})
    again = client.post(f"/api/library/rules/{rule}/bind/preview", json={"slugs": ["alpha"]})
    assert again.json() | {"digest": ""} == {"rule": rule, "gaining": [], "already": ["alpha"],
                                             "unknown": [], "digest": ""}
    out = client.post(f"/api/library/rules/{rule}/bind", json={"slugs": ["alpha"]})
    assert out.status_code == 200 and out.json()["bound"] == []
    assert _held(client, "alpha") == [rule]


def test_the_bind_never_drops_a_rule_the_routine_already_holds(bindable):
    """Additive only, deliberately: a wholesale `rules` payload unbinds by forgetting, and that
    hazard has no place in a route that touches many routines at once."""
    client, rule = bindable
    home = client.app.state.server.routines_home
    path = home / "alpha" / "routine.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    path.write_text(yaml.safe_dump({**raw, "rules": ["evidence-discipline"]}), encoding="utf-8")
    digest = client.post(f"/api/library/rules/{rule}/bind/preview",
                         json={"slugs": ["alpha"]}).json()["digest"]
    client.post(f"/api/library/rules/{rule}/bind",
                json={"slugs": ["alpha"], "impact_digest": digest})
    assert _held(client, "alpha") == ["evidence-discipline", rule]


def test_a_rule_or_a_routine_the_instance_does_not_have_is_a_404(bindable):
    """Named before anything is written, so the fleet is never half bound."""
    client, rule = bindable
    assert client.post("/api/library/rules/no-such-rule/bind/preview",
                       json={"slugs": ["alpha"]}).status_code == 404
    missing = client.post(f"/api/library/rules/{rule}/bind",
                          json={"slugs": ["alpha", "ghost"], "impact_digest": "x"})
    assert missing.status_code == 404 and "ghost" in missing.json()["detail"]
    assert _held(client, "alpha") == []
