"""Usage over every retained run of the routines and the conversations, by routine, model, endpoint,
day, kind and state. Slices rank by the whole context processed, both halves of the cache are
carried, and what nobody priced is counted rather than guessed."""

import yaml

from helpers import tmp_server
from rsched.config import EndpointConfig, ModelConfig, ServerConfig
from rsched.readmodels.stats.usage import aggregate
from run_builders import mk_run, usage_run


def _server(tmp_path) -> ServerConfig:
    """Endpoints and a catalog the routines' model names resolve against."""
    return tmp_server(tmp_path, create=False, conversations_home=tmp_path / "conversations",
                      endpoints={"claude": EndpointConfig(name="claude", kind="anthropic"),
                                 "openrouter": EndpointConfig(name="openrouter", kind="openai",
                                                              base_url="http://x")},
                      models={
                          "opus": ModelConfig(name="opus", endpoint="claude", model="opus"),
                          "glm": ModelConfig(name="glm", endpoint="openrouter",
                                             model="glm-5.2"),
                          "glm52": ModelConfig(name="glm52", endpoint="openrouter",
                                               model="z-ai/glm-5.2"),
                      })


def _mk_routine(home, slug, *, model_name="opus"):
    d = home / slug
    (d / "state").mkdir(parents=True)
    cfg = {
        "name": f"Test {slug}", "slug": slug, "enabled": True,
        "description": "A test routine.",
        "schedule": {"cron": "0 7 * * 1", "tz": "Etc/UTC"},
        "workflow": {"library_slug": "test-flow", "library_commit": "abc123"},
    }
    if model_name:  # None -> no models: block (the engine falls to system_model)
        cfg["models"] = {"main": model_name}
    (d / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return d


def test_every_slice_adds_up_the_same_runs(tmp_path):
    """The run's recorded `<endpoint>/<model>` splits into the two, and a bare model takes its
    routine's endpoint."""
    home = tmp_path / "routines"
    conv = tmp_path / "conversations"
    a = _mk_routine(home, "alpha", model_name="opus")
    b = _mk_routine(home, "beta", model_name="glm")
    c = _mk_routine(conv, "chat1", model_name="opus")

    usage_run(a, "20260712-070000", "finished", tin=100, tout=40, elapsed_s=60,
              model="claude/opus")
    usage_run(a, "20260713-070000", "failed", tin=50, tout=10, elapsed_s=30, model="opus")
    usage_run(b, "20260713-080000", "finished", tin=200, tout=60, cost=0.5, elapsed_s=90,
              model="openrouter/glm-5.2")
    usage_run(c, "20260713-090000", "finished", tin=10, tout=5, elapsed_s=15,
              model="claude/opus")

    agg = aggregate(_server(tmp_path))

    t = agg["totals"]
    assert t["runs"] == 4
    assert t["tokens_in"] == 360 and t["tokens_out"] == 115
    assert t["cost"] == 0.5
    assert t["elapsed_s"] == 195
    assert t["routines"] == 2 and t["conversations"] == 1
    # 3 finished, 1 failed -> 3/4
    assert t["success_rate"] == 0.75

    # by_endpoint attributes b's cost to openrouter; claude covers alpha + chat1
    assert agg["by_endpoint"]["openrouter"]["cost"] == 0.5
    assert agg["by_endpoint"]["claude"]["runs"] == 3
    # by_model buckets on the bare model id (endpoint prefix split off)
    assert agg["by_model"]["opus"]["runs"] == 3
    assert agg["by_model"]["glm-5.2"]["tokens_in"] == 200
    # by_kind separates routines vs conversations
    assert agg["by_kind"]["routine"]["runs"] == 3
    assert agg["by_kind"]["conversation"]["runs"] == 1
    # by_day buckets on the run-id date
    assert agg["by_day"]["2026-07-13"]["runs"] == 3
    assert agg["by_day"]["2026-07-12"]["runs"] == 1
    # by_state raw counts
    assert agg["by_state"]["finished"] == 3 and agg["by_state"]["failed"] == 1
    # by_routine carries endpoint/model attribution, sorted by tokens desc
    assert agg["by_routine"]["beta"]["endpoint"] == "openrouter"
    assert next(iter(agg["by_routine"])) == "beta"  # most tokens


def test_a_slice_ranks_by_the_whole_context_and_not_by_its_tokens(tmp_path):
    """Fresh and output tokens leave the cache out: ranked by those, a routine re-reading a huge
    context would stand below a small uncached one."""
    home = tmp_path / "routines"
    usage_run(_mk_routine(home, "rereads"), "20260712-070000", "finished", tin=10, tout=5,
              cached=900_000, model="claude/opus")
    usage_run(_mk_routine(home, "fresh"), "20260712-080000", "finished", tin=5000, tout=900,
              model="openrouter/glm-5.2")
    agg = aggregate(_server(tmp_path))
    assert list(agg["by_routine"]) == ["rereads", "fresh"]
    assert list(agg["by_endpoint"]) == ["claude", "openrouter"]


def test_every_slice_carries_both_halves_of_the_cache_traffic(tmp_path):
    """Reads alone cannot tell a working cache from a broken one: a collapsed cache still reads its
    static prefix while it re-writes the conversation each turn. Per endpoint, one bad transport
    shows in a healthy total."""
    home = tmp_path / "routines"
    good = _mk_routine(home, "good", model_name="opus")
    bad = _mk_routine(home, "bad", model_name="glm")
    usage_run(good, "20260712-070000", "finished", tin=100, tout=40,
              cached=900_000, cache_write=20_000, model="claude/opus")
    usage_run(bad, "20260712-080000", "finished", tin=100, tout=40,
              cached=300_000, cache_write=900_000, model="openrouter/glm-5.2")

    agg = aggregate(_server(tmp_path))

    assert agg["totals"]["tokens_cached"] == 1_200_000
    assert agg["totals"]["tokens_cache_write"] == 920_000
    claude = agg["by_endpoint"]["claude"]
    router = agg["by_endpoint"]["openrouter"]
    assert claude["tokens_cached"] / (claude["tokens_cached"] + claude["tokens_cache_write"]) > 0.9
    assert router["tokens_cached"] / (router["tokens_cached"] + router["tokens_cache_write"]) < 0.5
    assert {r["tokens_cache_write"] for r in agg["runs"]} == {20_000, 900_000}


def test_a_routine_naming_no_model_is_attributed_to_the_instances_default(tmp_path):
    """The engine's own precedence. A model id holding a slash splits on the first one alone."""
    home = tmp_path / "routines"
    d = _mk_routine(home, "improver", model_name=None)
    usage_run(d, "20260713-070000", "finished", tin=100, tout=20, cost=0.55,
              model="openrouter/z-ai/glm-5.2")
    usage_run(d, "20260712-070000", "finished", tin=10, tout=5)

    server = _server(tmp_path)
    server.system_model = "glm52"   # catalog name → openrouter / z-ai/glm-5.2
    agg = aggregate(server)

    assert "unknown" not in agg["by_endpoint"] and "unknown" not in agg["by_model"]
    assert agg["by_endpoint"]["openrouter"]["runs"] == 2
    assert agg["by_model"]["z-ai/glm-5.2"]["runs"] == 2
    assert agg["by_model"]["z-ai/glm-5.2"]["cost"] == 0.55
    r = agg["by_routine"]["improver"]
    assert r["endpoint"] == "openrouter" and r["model"] == "z-ai/glm-5.2"


def test_what_a_run_recorded_beats_what_its_routine_names(tmp_path):
    """A switch in the middle of a run is attributed to the model that served it."""
    home = tmp_path / "routines"
    d = _mk_routine(home, "switcher", model_name="opus")
    usage_run(d, "20260713-070000", "finished", tin=10, tout=5,
              model="openrouter/z-ai/glm-5.2")

    agg = aggregate(_server(tmp_path))

    assert agg["by_endpoint"]["openrouter"]["runs"] == 1
    assert agg["by_model"]["z-ai/glm-5.2"]["runs"] == 1
    assert "claude" not in agg["by_endpoint"]


def test_a_run_is_of_an_unknown_model_only_when_nothing_names_one(tmp_path):
    """Neither the run, nor the routine, nor the instance."""
    home = tmp_path / "routines"
    d = _mk_routine(home, "legacy", model_name=None)
    usage_run(d, "20260712-070000", "finished", tin=1, tout=1)

    agg = aggregate(_server(tmp_path))

    assert agg["by_endpoint"]["unknown"]["runs"] == 1
    assert agg["by_model"]["unknown"]["runs"] == 1
    r = agg["by_routine"]["legacy"]
    assert r["endpoint"] == "unknown" and r["model"] == "unknown"


def test_an_instance_without_a_run_has_no_success_rate(tmp_path):
    """None and not zero: nothing was graded."""
    agg = aggregate(_server(tmp_path))
    assert agg["totals"]["runs"] == 0
    assert agg["totals"]["success_rate"] is None
    assert agg["by_routine"] == {}


def test_a_free_run_and_an_unpriced_one_are_told_apart_in_every_slice(tmp_path):
    """Both add nothing to the list price, so each slice counts the runs nobody priced beside it. A run
    that ended before its first model call used nothing and is neither."""
    home = tmp_path / "routines"
    a = _mk_routine(home, "alpha")
    for n, usage in enumerate(({"in": 100, "out": 40, "notional": 0.0}, {"in": 100, "out": 40},
                               {"in": 100, "out": 40, "notional": 0.5}, {"in": 0, "out": 0})):
        mk_run(a, f"2026071{n}-070000", "finished", usage=usage, model="claude/opus")
    agg = aggregate(_server(tmp_path))
    for row in (agg["totals"], agg["by_routine"]["alpha"], agg["by_model"]["opus"],
                agg["by_kind"]["routine"]):
        assert (row["runs"], row["unpriced_runs"], row["notional"]) == (4, 1, 0.5)
    assert [r["unpriced_runs"] for r in agg["runs"]] == [0, 1, 0, 0]
