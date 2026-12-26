"""The readers of `rsched.api`: they answer as the engine does, hand out no credential, and say
"not allowed" where the scheduler's own readers would say "nothing there"."""

from __future__ import annotations

import json

import pytest
import yaml

from helpers import declare_outcome, tmp_server
from rsched import api
from rsched.config import EndpointConfig, ModelConfig, RoutineConfig
from rsched.endpoints import EndpointRegistry
from rsched.endpoints.catalog import limits
from rsched.permissions.capabilities import SETTING_DEFAULTS
from rsched.permissions.grantpolicy import load_policy
from rsched.runs.usage_stream import log_workflow_usage, stream_path

TS = "20261201-070000"


@pytest.fixture
def server(tmp_path):
    return tmp_server(
        tmp_path, system_model="big", system_tool_call_model="small", system_effort="high",
        endpoints={"ep": EndpointConfig(name="ep", kind="openai", api_key="sk-secret")},
        models={"big": ModelConfig(name="big", endpoint="ep", model="m-big", fallbacks=["small"]),
                "small": ModelConfig(name="small", endpoint="ep", model="m-small")})


def _routine(tmp_path, **fields) -> RoutineConfig:
    return RoutineConfig(slug="r", dir=tmp_path / "routines" / "r", **fields)


def test_the_server_config_carries_no_credential(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({
        "token": "T-SECRET", "routine_token": "R-SECRET", "port": 9000,
        "endpoints": {"ep": {"kind": "openai", "api_key": "E-SECRET"}},
        "decision_endpoints": {"d": {"protocol": "systemone", "base_url": "http://d", "api_key": "D-SECRET"}}}),
        encoding="utf-8")
    config, problems = api.load_server_config(path)
    assert (config.port, set(config.endpoints), set(config.decision_endpoints)) == (
        9000, {"ep"}, {"d"}), problems
    assert "SECRET" not in config.model_dump_json()


@pytest.mark.parametrize("fields", [{}, {"models": {"main": "small"}, "efforts": {"main": "low"}}])
@pytest.mark.parametrize("role", ["main", "tool_call"])
def test_a_role_resolves_to_what_the_engine_runs(tmp_path, server, role, fields):
    cfg = _routine(tmp_path, **fields)
    engine = [ref for _, ref in EndpointRegistry(server).for_model_chain(
        role, cfg.models, cfg.efforts)]
    ours = api.resolve_role(server, cfg, role)
    assert [(m.name, m.model, m.effort, m.context_tokens, m.max_tokens) for m in ours] == [
        (r.name, r.model, r.effort, r.context_tokens, r.max_tokens) for r in engine]


def test_the_roles_with_a_rule_of_their_own(tmp_path, server):
    cfg = _routine(tmp_path, models={"main": "small"})
    assert api.resolve_role(server, cfg, "uncensored") == []
    assert [m.name for m in api.resolve_role(server, cfg, "supervisor")] == ["small"]
    with pytest.raises(ValueError, match="no chat role"):
        api.resolve_role(server, cfg, "decision")
    with pytest.raises(LookupError, match="not in the catalog"):
        api.resolve_model(server, "ghost")


def test_a_limit_that_cannot_be_looked_up_is_unknown_and_not_a_default(tmp_path, server):
    cache = limits.cache_path(server.routines_home)
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"ep|m-big": {"context_tokens": 77_000}}), encoding="utf-8")
    assert api.resolve_model(server, "big").context_tokens == 77_000
    cache.chmod(0)
    assert api.resolve_model(server, "big").context_tokens is None
    server.models["big"].context_tokens = 50_000
    assert api.resolve_model(server, "big").context_tokens == 50_000


def test_an_unreadable_usage_stream_is_an_error_and_a_missing_one_is_empty(tmp_path, server):
    assert api.usage_runs(server.routines_home) == []
    log_workflow_usage(server.routines_home, routine="r", run_id=f"r:{TS}", workflow="w", depth=0,
                       status="ok", turns=3, usage={"in": 5, "out": 2})
    assert [r["tokens"] for r in api.usage_runs(server.routines_home)] == [7]
    stream_path(server.routines_home).chmod(0)
    for read in (lambda: api.usage_runs(server.routines_home),
                 lambda: api.routine_health(server, server.routines_home / "r")):
        with pytest.raises(PermissionError, match="read root"):
            read()


@pytest.mark.parametrize("sealed", ["routines", "routines/r/runs", "conversations"])
def test_a_folder_that_cannot_be_listed_is_not_a_fleet_without_runs(tmp_path, server, sealed):
    server.conversations_home = tmp_path / "conversations"
    (server.routines_home / "r" / "runs" / TS).mkdir(parents=True)
    server.conversations_home.mkdir()
    assert api.cache_gap(server)["totals"]["undetermined"] == 1
    folder = tmp_path / sealed
    folder.chmod(0)
    try:
        with pytest.raises(PermissionError, match="read root"):
            api.cache_gap(server)
    finally:
        folder.chmod(0o700)


def test_a_run_is_read_as_the_engine_reads_it(tmp_path):
    routine = tmp_path / "r"
    run = routine / "runs" / TS
    assert api.run_events(run) is None
    assert api.run_overhead(run, routine) is None
    assert api.run_frictions(run) is None
    run.mkdir(parents=True)
    action = {"kind": "write_file", "path": "report.md"}
    failed = {"kind": "script", "name": "count"}
    events = [{"type": "header", "run_id": f"r:{TS}"},
              {"type": "assistant_action", "payload": action},
              {"type": "observation", "payload": {"kind": "write_file"}},
              {"type": "assistant_action", "payload": failed},
              {"type": "observation", "payload": {**failed, "exit": 1}}]
    transcript = run / "transcript.jsonl"
    transcript.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    assert api.run_events(run) == events
    assert api.classify_action(action, {}, routine) == api.TASK
    counts = api.run_overhead(run, routine)
    assert counts is not None
    assert (counts[api.TASK], counts[api.FRICTION]) == (1, 1)
    assert api.run_frictions(run) == {"script:count": 1}
    transcript.chmod(0)
    with pytest.raises(PermissionError):
        api.run_events(run)


def test_the_allowed_actions_follow_the_routines_own_capabilities(tmp_path, server):
    without = api.allowed_actions(server, _routine(tmp_path, capabilities={"actions": []}))
    held = api.allowed_actions(server, _routine(tmp_path, capabilities={"actions": ["shell"]}))
    assert "shell" not in without
    assert set(held) - set(without) == {"shell"}
    assert "finish" in without
    assert "util" in api.kind_prose("util")
    assert api.kind_prose("script") == ""


def _reserve(server, slug: str, requires: str):
    doc = server.permissions_home / f"{slug}.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text(f"---\ntags: [fixture]\nrequires: {requires}\n---\n# {slug}\n", encoding="utf-8")
    return doc


def test_what_the_library_reserves_names_the_document_behind_each(server):
    """The same documents the engine refuses a call by, so a revised document shows as a change of
    authority though no routine.yaml moved."""
    assert api.reservations(server) == api.Reservations(utils={}, verbs={}, actions={})
    _reserve(server, "letters", "{utils: ['chat:send', mail]}")
    _reserve(server, "post", "{utils: [mail], actions: [shell]}")
    assert api.reservations(server) == api.Reservations(
        utils={"mail": ("letters", "post")}, verbs={"chat": {"send": ("letters",)}},
        actions={"shell": ("post",)})


@pytest.mark.parametrize("sealed", ["the document", "the folder"])
def test_a_document_that_cannot_be_read_is_not_one_that_reserves_nothing(server, sealed):
    doc = _reserve(server, "letters", "{utils: [mail]}")
    target = doc if sealed == "the document" else doc.parent
    target.chmod(0)
    try:
        with pytest.raises(PermissionError, match="read root"):
            api.reservations(server)
    finally:
        target.chmod(0o700)


def test_a_setting_left_out_has_the_value_the_engine_enforces(tmp_path, server):
    held = {"actions": ["shell"], "reminders": "local", "confirm": "sometimes"}
    got = api.effective_settings(_routine(tmp_path, capabilities=held))
    assert (got["reminders"], got["confirm"], got["runs"], got["jobs"]) == (
        "local", "always", "last", "off")
    policy = load_policy(server.permissions_home, [], held)
    assert (policy.reminders, policy.confirm, policy.run_history, policy.jobs) == (
        got["reminders"], got["confirm"], got["runs"], got["jobs"])
    assert set(got) == set(SETTING_DEFAULTS)


def test_a_change_is_judged_from_the_usage_records():
    before = [{"status": "failed"}] * 3
    after = [{"status": "ok"}] * 3
    assert api.judge_change(before, after)["dimensions"]["correctness"] == "better"


def test_a_routine_loads_with_its_problems(make_routine):
    d = make_routine(slug="r")
    declare_outcome(d)
    cfg, _problems = api.load_routine(d)
    assert cfg is not None and cfg.slug == "r"
