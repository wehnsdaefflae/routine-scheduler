"""Usage statistics aggregation across the routines + conversations homes."""

import json

import yaml

from helpers import tmp_server
from rsched.config import EndpointConfig, ModelConfig, ServerConfig
from rsched.readmodels.stats.spend import monthly_spend
from rsched.readmodels.stats.usage import aggregate
from rsched.runs.usage_stream import log_workflow_usage
from run_builders import mk_run, usage_run


def _server(tmp_path) -> ServerConfig:
    # endpoints + a catalog the routines' model NAMES resolve against (stats resolves a
    # routine's main model to attribute legacy runs whose status.json lacks the model)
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


def test_aggregate_rolls_up_every_slice(tmp_path):
    home = tmp_path / "routines"
    conv = tmp_path / "conversations"
    a = _mk_routine(home, "alpha", model_name="opus")
    b = _mk_routine(home, "beta", model_name="glm")
    c = _mk_routine(conv, "chat1", model_name="opus")

    # status.json records the resolved "<endpoint>/<model>"; one bare legacy value stays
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


def test_aggregate_carries_both_halves_of_the_cache_ratio(tmp_path):
    """Reads alone cannot tell a healthy run from a broken one — a collapsed cache still
    reports reads (the static prefix keeps hitting) while re-writing the conversation every
    turn. Both counters ride every slice so the ratio is computable per endpoint, which is
    the granularity the September 2026 regression actually had.
    """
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
    # the per-endpoint split is what makes ONE bad transport visible in a healthy total
    claude = agg["by_endpoint"]["claude"]
    router = agg["by_endpoint"]["openrouter"]
    assert claude["tokens_cached"] / (claude["tokens_cached"] + claude["tokens_cache_write"]) > 0.9
    assert router["tokens_cached"] / (router["tokens_cached"] + router["tokens_cache_write"]) < 0.5
    # …and the per-run records the charts slice carry it too
    assert {r["tokens_cache_write"] for r in agg["runs"]} == {20_000, 900_000}


def test_aggregate_no_models_block_falls_back_to_system_model(tmp_path):
    """A routine without a models: block runs on the server's system_model (the engine's
    for_model fallback) — its runs must not land in the "unknown" buckets."""
    home = tmp_path / "routines"
    d = _mk_routine(home, "improver", model_name=None)
    # a modern run records the resolved model; a legacy run recorded nothing
    usage_run(d, "20260713-070000", "finished", tin=100, tout=20, cost=0.55,
              model="openrouter/z-ai/glm-5.2")
    usage_run(d, "20260712-070000", "finished", tin=10, tout=5)

    server = _server(tmp_path)
    server.system_model = "glm52"   # catalog name → openrouter / z-ai/glm-5.2
    agg = aggregate(server)

    assert "unknown" not in agg["by_endpoint"] and "unknown" not in agg["by_model"]
    assert agg["by_endpoint"]["openrouter"]["runs"] == 2
    # a model id containing "/" splits on the FIRST slash only
    assert agg["by_model"]["z-ai/glm-5.2"]["runs"] == 2
    assert agg["by_model"]["z-ai/glm-5.2"]["cost"] == 0.55
    r = agg["by_routine"]["improver"]
    assert r["endpoint"] == "openrouter" and r["model"] == "z-ai/glm-5.2"


def test_aggregate_recorded_model_beats_routine_config(tmp_path):
    """status.json's resolved "<endpoint>/<model>" wins over routine.yaml — a mid-run
    switch_model attributes to the model that actually served the run."""
    home = tmp_path / "routines"
    d = _mk_routine(home, "switcher", model_name="opus")
    usage_run(d, "20260713-070000", "finished", tin=10, tout=5,
              model="openrouter/z-ai/glm-5.2")

    agg = aggregate(_server(tmp_path))

    assert agg["by_endpoint"]["openrouter"]["runs"] == 1
    assert agg["by_model"]["z-ai/glm-5.2"]["runs"] == 1
    assert "claude" not in agg["by_endpoint"]


def test_aggregate_unknown_only_when_unattributable(tmp_path):
    """No models: block, no system_model, no recorded model — the one genuinely
    unattributable (legacy) case keeps the "unknown" buckets."""
    home = tmp_path / "routines"
    d = _mk_routine(home, "legacy", model_name=None)
    usage_run(d, "20260712-070000", "finished", tin=1, tout=1)

    agg = aggregate(_server(tmp_path))

    assert agg["by_endpoint"]["unknown"]["runs"] == 1
    assert agg["by_model"]["unknown"]["runs"] == 1
    r = agg["by_routine"]["legacy"]
    assert r["endpoint"] == "unknown" and r["model"] == "unknown"


def test_aggregate_empty_homes(tmp_path):
    agg = aggregate(_server(tmp_path))
    assert agg["totals"]["runs"] == 0
    assert agg["totals"]["success_rate"] is None
    assert agg["by_routine"] == {}


def test_monthly_spend_reads_the_durable_stream(tmp_path):
    """Monthly per-routine spend comes from workflow-usage.jsonl (survives run retention):
    depth-0 entries only (a parent's usage already folds its children in), background-task
    slugs attributed to their owner, malformed/dateless lines skipped, routines ordered by
    latest-month context volume (the whole context processed — `tokens` leaves the cache out)."""
    s = ServerConfig()
    s.routines_home = tmp_path / "routines"
    ctrl = s.routines_home / ".control"
    ctrl.mkdir(parents=True)
    entries = [
        {"ts": "2026-06-20T10:00:00+00:00", "routine": "alpha", "depth": 0,
         "tokens": 1000, "volume": 90_000, "notional_cost": 0.4, "cost": 0.5},
        {"ts": "2026-07-01T10:00:00+00:00", "routine": "alpha", "depth": 0,
         "tokens": 3000, "volume": 300_000, "notional_cost": 1.2, "cost": 1.5},
        {"ts": "2026-07-02T10:00:00+00:00", "routine": "alpha", "depth": 1,
         "tokens": 999_999, "cost": 9.0},                      # child — already in the parent
        {"ts": "2026-07-03T11:00:00+00:00", "routine": "bg-chat-1a2b3c4d", "depth": 0,
         "tokens": 500, "volume": 500},                        # detached task → owner "chat"
        {"ts": "", "routine": "x", "depth": 0, "tokens": 5},   # dateless → skipped
    ]
    with (ctrl / "workflow-usage.jsonl").open("w", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e) + "\n")
        fh.write("not json\n")
    m = monthly_spend(s)
    assert m["months"] == ["2026-06", "2026-07"]
    assert m["by_routine"]["alpha"]["2026-07"] == {"runs": 1, "tokens": 3000,
                                                   "volume": 300_000, "notional": 1.2,
                                                   "unpriced_runs": 0, "cost": 1.5, "referrals": 0}
    assert m["by_routine"]["alpha"]["2026-06"]["tokens"] == 1000
    assert m["by_routine"]["chat"]["2026-07"] == {"runs": 1, "tokens": 500, "volume": 500,
                                                  "notional": 0.0, "unpriced_runs": 1,
                                                  "cost": 0.0,
                                                  "referrals": 0}
    assert list(m["by_routine"]) == ["alpha", "chat"]          # latest-month volume, desc


def test_monthly_spend_counts_a_continued_run_once(tmp_path):
    """Each leg of a continued run appends its own record: its tokens and cost are the leg's
    own, its `referrals` the run's running total (a resumed leg reseeds it). Per record, one
    run read as two and its referrals counted the first leg's again."""
    s = ServerConfig()
    s.routines_home = tmp_path / "routines"
    ctrl = s.routines_home / ".control"
    ctrl.mkdir(parents=True)
    legs = [{"run_id": "alpha:1", "ts": "2026-07-01T10:00:00+00:00", "routine": "alpha",
             "depth": 0, "tokens": 100, "cost": 0.25, "referrals": 1},
            {"run_id": "alpha:1", "ts": "2026-07-01T12:00:00+00:00", "routine": "alpha",
             "depth": 0, "tokens": 50, "cost": 0.25, "referrals": 3}]
    (ctrl / "workflow-usage.jsonl").write_text(
        "".join(json.dumps(leg) + "\n" for leg in legs), encoding="utf-8")
    assert monthly_spend(s)["by_routine"]["alpha"]["2026-07"] == {
        "runs": 1, "tokens": 150, "volume": 0, "notional": 0.0, "unpriced_runs": 1,
        "cost": 0.5, "referrals": 3}


def test_a_free_run_and_an_unpriced_one_are_told_apart(tmp_path):
    """Both add 0 to a slice's `notional`, so each slice also counts the runs nobody priced. A
    run that ended before its first model call used nothing and is neither."""
    home = tmp_path / "routines"
    a = _mk_routine(home, "alpha")
    free, unpriced, priced = ({"in": 100, "out": 40, "notional": 0.0}, {"in": 100, "out": 40},
                              {"in": 100, "out": 40, "notional": 0.5})
    for n, usage in enumerate((free, unpriced, priced, {"in": 0, "out": 0})):
        mk_run(a, f"2026071{n}-070000", "finished", usage=usage, model="claude/opus")
    server = _server(tmp_path)
    agg = aggregate(server)
    for row in (agg["totals"], agg["by_routine"]["alpha"], agg["by_model"]["opus"],
                agg["by_kind"]["routine"]):
        assert (row["runs"], row["unpriced_runs"], row["notional"]) == (4, 1, 0.5)
    assert [r["unpriced_runs"] for r in agg["runs"]] == [0, 1, 0, 0]

    for n, usage in enumerate((free, unpriced, priced)):
        log_workflow_usage(home, routine="alpha", run_id=f"alpha:{n}", workflow="w", depth=0,
                           status="ok", turns=1, usage=usage)
    (cell,) = monthly_spend(server)["by_routine"]["alpha"].values()
    assert (cell["runs"], cell["unpriced_runs"], cell["notional"]) == (3, 1, 0.5)


def test_monthly_spend_without_stream(tmp_path):
    s = ServerConfig()
    s.routines_home = tmp_path / "routines"
    assert monthly_spend(s) == {"months": [], "by_routine": {}}


# The three D33 `claude_usage` tests lived here until 0.295.0. The local token tally they covered
# is gone: it could not express "% remaining" in principle. The account-usage surface that
# replaced it was itself removed on the operator's instruction — the scheduler keeps the model
# endpoints and nothing about subscriptions — so what the console shows now is a token PACE with
# no ceiling claimed (`readmodels/stats/token_pace.py`, `tests/readmodels/stats/test_token_pace.py`).


def test_recipe_sizes(tmp_path):
    """F371: per-routine recipe bytes (main.md + stages/ + tuning.yaml) for the Stats
    tab's instruction-mass bars; a dir without git history reports no trend baseline
    (the chip hides) instead of erroring."""
    from rsched.readmodels.stats.recipe_size import recipe_sizes

    s = ServerConfig()
    s.routines_home = tmp_path / "routines"
    d = s.routines_home / "alpha"
    (d / "stages").mkdir(parents=True)
    (d / "routine.yaml").write_text("slug: alpha\n", encoding="utf-8")
    (d / "main.md").write_text("x" * 100, encoding="utf-8")
    (d / "stages" / "one.md").write_text("y" * 50, encoding="utf-8")
    (d / "tuning.yaml").write_text("z" * 10, encoding="utf-8")
    (s.routines_home / "not-a-routine").mkdir()          # no routine.yaml → skipped
    # a revision in flight: `paths.atomic_write` stages it as a dot-file beside its target,
    # which is not recipe and must not count it twice
    (d / "stages" / ".one.md.k2j4x8.tmp").write_text("y" * 55, encoding="utf-8")
    out = recipe_sizes(s)
    assert out["trend_days"] == 30
    assert out["by_routine"] == {"alpha": {"chars": 160, "chars_baseline": None}}
