"""The MODEL CATALOG ROW surface of `config_patch` — `{"model_row": {...}}` and its apply
route. The instance surface seals the catalogs because an entry carries credentials, which is
true of an endpoint row and of nothing on a model row; these are the claims that keep the lifted
seal as narrow as the operator drew it, in the module that owns that one subject.
"""

from __future__ import annotations

import yaml

from helpers import server_for, transcript_events
from rsched.core.paths import read_json
from rsched.engine.loop.runtime import run_routine
from scripted_endpoint import finish

TS = "20261221-150000"


def _models(tmp_path) -> dict:
    return yaml.safe_load((tmp_path / "config.yaml").read_text()).get("models") or {}


def _refusal(run_dir) -> str:
    obs = next(e for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("error"))
    return obs["payload"]["error"]


# ---------------------------------------------------------------- the filing check (engine)

def test_a_model_row_patch_is_filed_with_its_surface_intact(make_routine, scripted):
    """The engine accepts `{"model_row": {...}}` and files it whole. Like `server`, the key
    names the surface AND carries the body, so it must survive onto the record for the apply
    to find it — and the row's name travels inside it."""
    d = make_routine(slug="cfgopt")
    patch = {"model_row": {"name": "flash-uncensored", "endpoint": "plain-openai"}}
    scripted([
        {"say": "propose the row change", "kind": "ask_user", "mode": "deferred",
         "question": "Move that model to the endpoint that enforces no grammar?",
         "config_patch": patch},
        finish(),
    ])
    status, _ = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
    assert len(recs) == 1 and recs[0]["config_patch"] == patch
    assert "config_target" not in recs[0]      # a catalog row is nobody's routine


def test_a_row_field_outside_the_allow_list_is_refused_at_filing(make_routine, scripted):
    """The narrowness IS the decision, so the refusal arrives on the turn that asked. `model`
    identifies the row: changing it replaces the model rather than adjusting it."""
    d = make_routine(slug="cfgopt2")
    scripted([
        {"say": "propose a sealed field", "kind": "ask_user", "mode": "deferred",
         "question": "Point it at another provider id?",
         "config_patch": {"model_row": {"name": "m", "model": "other/id"}}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    err = _refusal(run_dir)
    assert "'model'" in err and "context_tokens" in err   # refused, and the vocabulary named


def test_a_row_patch_naming_no_row_is_refused(make_routine, scripted):
    """This surface changes ONE EXISTING row, so a body that names no row names no subject —
    and the apply would have nothing to address."""
    d = make_routine(slug="cfgopt3")
    scripted([
        {"say": "propose without a row", "kind": "ask_user", "mode": "deferred",
         "question": "Widen the window?", "config_patch": {"model_row": {"max_tokens": 8000}}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    assert "`name`" in _refusal(run_dir)


def test_a_row_patch_naming_no_field_is_refused(make_routine, scripted):
    """A body of only `name` reads as a change and applies nothing — the quietest way to
    report a config change that never happened."""
    d = make_routine(slug="cfgopt4")
    scripted([
        {"say": "propose nothing", "kind": "ask_user", "mode": "deferred",
         "question": "Change it?", "config_patch": {"model_row": {"name": "m"}}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    assert "no field to change" in _refusal(run_dir)


def test_a_patch_mixing_the_row_surface_with_routine_fields_is_refused(make_routine, scripted):
    """One patch, one apply route. A mixed body would need two PATCHes, and the half that
    landed would settle the decision as handled while the other half silently did not."""
    d = make_routine(slug="cfgopt5")
    scripted([
        {"say": "propose both at once", "kind": "ask_user", "mode": "deferred",
         "question": "Both?",
         "config_patch": {"model_row": {"name": "m", "temperature": 0.2},
                          "budgets": {"max_turns": 10}}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    assert not list((d / "questions" / "pending").glob("*.json"))
    assert "two decisions" in _refusal(run_dir)


def test_a_row_patch_is_never_applied_autonomously(make_routine, scripted):
    """`config_confirm` is a PER-ROUTINE dial, and the model catalog is the instance's — every
    routine draws from it. So the one surface a routine may apply for itself can never reach a
    catalog row, however high its own dial is set."""
    d = make_routine(slug="cfgopt6")
    (d / "routine.yaml").write_text(
        (d / "routine.yaml").read_text().rstrip("\n")
        + "\ncapabilities:\n  config_confirm: never\n", encoding="utf-8")
    scripted([
        {"say": "propose the row change", "kind": "ask_user", "mode": "deferred",
         "question": "Widen that model's window?",
         "config_patch": {"model_row": {"name": "m", "context_tokens": 300000}}},
        finish(),
    ])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    recs = [read_json(p) for p in (d / "questions" / "pending").glob("*.json")]
    # filed as a DECISION, not queued for an autonomous apply
    assert len(recs) == 1 and not recs[0].get("config_applied")
    # …and the run is told WHY in terms of this surface. The generic fallback would refuse it
    # too, as an unknown routine field — which is the right outcome reached by an accidental
    # route, and would read to the model as "that field is not autonomous at this level"
    # rather than "the catalog is not yours". The reason is the guard.
    why = next(e["payload"]["config_not_applied"] for e in transcript_events(run_dir)
               if e["type"] == "observation" and e["payload"].get("config_not_applied"))
    reason = why if isinstance(why, str) else " ".join(why)
    assert "catalog" in reason and "fleet" in reason


# ---------------------------------------------------------------- the apply route (web)

def test_the_apply_route_changes_one_leaf_and_leaves_the_rest_of_the_row(api_client):
    """PATCH semantics are the point: the proposal names one field of one row, and everything
    else about that row — and every other row — keeps its value."""
    c, tmp_path = api_client
    assert c.post("/api/settings/endpoints", json={
        "name": "plain", "kind": "openai", "base_url": "http://x/v1"}).json()["ok"]
    assert c.post("/api/settings/models", json={
        "name": "row-a", "endpoint": "plain", "model": "vendor/a",
        "temperature": 0.5, "max_tokens": 4096}).json()["ok"]
    assert c.post("/api/settings/models", json={
        "name": "row-b", "endpoint": "plain", "model": "vendor/b"}).json()["ok"]

    r = c.patch("/api/settings/models/row-a/row", json={"max_tokens": 8192})
    assert r.status_code == 200, r.text
    # `updated` is what the Decisions page's honesty gate compares its sent keys against, so it
    # must name every applied field — an under-report tells the operator it did not land
    assert r.json()["updated"] == ["max_tokens"]
    rows = _models(tmp_path)
    assert rows["row-a"]["max_tokens"] == 8192
    assert rows["row-a"]["temperature"] == 0.5 and rows["row-a"]["model"] == "vendor/a"
    assert rows["row-b"]["endpoint"] == "plain"


def test_the_live_server_object_mirrors_the_row_patch(api_client):
    """The daemon holds ONE long-lived ServerConfig that every request and every run's model
    resolution reads; a write that is not mirrored back is invisible until a restart — the
    operator would see "applied" while every run kept using the old row."""
    c, _ = api_client
    assert c.post("/api/settings/endpoints", json={
        "name": "plain", "kind": "openai", "base_url": "http://x/v1"}).json()["ok"]
    assert c.post("/api/settings/endpoints", json={
        "name": "other", "kind": "openai", "base_url": "http://y/v1"}).json()["ok"]
    assert c.post("/api/settings/models", json={
        "name": "row-a", "endpoint": "plain", "model": "vendor/a"}).json()["ok"]
    assert c.patch("/api/settings/models/row-a/row",
                   json={"endpoint": "other"}).json()["ok"]
    served = {m["name"]: m for m in c.get("/api/settings/models").json()["models"]}
    assert served["row-a"]["endpoint"] == "other"


def test_the_apply_route_refuses_a_field_outside_the_allow_list(api_client):
    """THE boundary claim: the allow-list is enforced in the APPLY ROUTE, not in the calling
    run's restraint. A caller reaching this route directly meets the same gate the filing
    check applies — identity, routing and anything credential-shaped."""
    c, tmp_path = api_client
    assert c.post("/api/settings/endpoints", json={
        "name": "plain", "kind": "openai", "base_url": "http://x/v1"}).json()["ok"]
    assert c.post("/api/settings/models", json={
        "name": "row-a", "endpoint": "plain", "model": "vendor/a"}).json()["ok"]
    before = _models(tmp_path)
    for sealed in ({"model": "vendor/other"}, {"name": "renamed"},
                   {"fallbacks": ["row-a"]}, {"api_key": "sk-new"}, {"note": "use me"}):
        r = c.patch("/api/settings/models/row-a/row", json=sealed)
        assert r.status_code == 422, (sealed, r.status_code, r.text)
        assert next(iter(sealed)) in r.text          # the refusal names the field
    assert _models(tmp_path) == before               # and nothing was written


def test_the_route_never_creates_a_row(api_client):
    """Creation stays operator-only, so an unknown row is a 404 rather than a row this route
    brings into being — the difference between adjusting the catalog and writing it."""
    c, tmp_path = api_client
    r = c.patch("/api/settings/models/not-a-row/row", json={"max_tokens": 1024})
    assert r.status_code == 404 and "not-a-row" in r.text
    assert "not-a-row" not in _models(tmp_path)


def test_the_apply_route_refuses_a_value_the_loader_would_reject(api_client):
    """ALL OR NOTHING, judged before anything is written: a catalog row a restart cannot load
    would leave the instance with a decision recorded as applied and a value not in effect."""
    c, tmp_path = api_client
    assert c.post("/api/settings/endpoints", json={
        "name": "plain", "kind": "openai", "base_url": "http://x/v1"}).json()["ok"]
    assert c.post("/api/settings/models", json={
        "name": "row-a", "endpoint": "plain", "model": "vendor/a"}).json()["ok"]
    before = _models(tmp_path)
    r = c.patch("/api/settings/models/row-a/row", json={"endpoint": "no-such-endpoint"})
    assert r.status_code == 400 and "no-such-endpoint" in r.text
    r = c.patch("/api/settings/models/row-a/row", json={"context_tokens": "wide"})
    assert r.status_code == 422, r.text
    assert _models(tmp_path) == before
