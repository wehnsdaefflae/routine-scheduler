"""`GET /api/stats`, in the shape the Stats tab reads: the totals of its cards, the slices of its
tables, one row per run for its charts, and what the instance spent. The arithmetic of each part
is tested with its read model.
"""

from __future__ import annotations

import pytest

from helpers import write_usage_stream
from run_builders import mk_run, usage_run


@pytest.fixture
def instance(api_client, make_routine):
    """(client, the dir of the one routine `alpha`)."""
    client, _ = api_client
    return client, make_routine(slug="alpha")


def _stats(client) -> dict:
    r = client.get("/api/stats")
    assert r.status_code == 200, r.text
    return r.json()


def test_the_runs_are_served_as_totals_slices_and_rows(instance):
    """A run that recorded no model is counted under the instance's own."""
    client, d = instance
    usage_run(d, "20260713-070000", "failed", tin=50, tout=10, elapsed_s=30)
    usage_run(d, "20260712-070000", "finished", tin=100, tout=40, cost=0.25, elapsed_s=60,
              model="dummy/m")
    stats = _stats(client)
    totals = stats["totals"]
    assert (totals["runs"], totals["tokens_in"], totals["tokens_out"]) == (2, 150, 50)
    assert (totals["cost"], totals["elapsed_s"], totals["success_rate"]) == (0.25, 90, 0.5)
    assert (totals["routines"], totals["conversations"]) == (1, 0)
    row = stats["by_routine"]["alpha"]
    assert (row["kind"], row["runs"], row["elapsed_s"]) == ("routine", 2, 90)
    assert (row["tokens_in"], row["tokens_out"], row["cost"]) == (150, 50, 0.25)
    for slices, key in (("by_endpoint", "dummy"), ("by_model", "m"), ("by_kind", "routine")):
        assert stats[slices][key]["runs"] == 2, slices
    assert stats["by_state"] == {"finished": 1, "failed": 1}
    assert set(stats["by_day"]) == {"2026-07-12", "2026-07-13"}
    first, second = stats["runs"]
    assert (first["day"], second["day"]) == ("2026-07-12", "2026-07-13")
    assert first["kind"] == "routine"
    assert (first["routine"], first["state"], first["model"], first["endpoint"]) == (
        "alpha", "finished", "m", "dummy")
    assert (first["tokens_in"], first["tokens_out"], first["cost"], first["elapsed_s"]) == (
        100, 40, 0.25, 60)
    assert stats["monthly"] == {"months": [], "by_routine": {}}


def test_what_was_spent_counts_every_token_class_and_no_price_that_is_not_known(instance,
                                                                                make_routine):
    """A re-read cache is most of a run's volume, so the busiest routine is not the one with the
    most fresh tokens. A run at no recorded price is counted as unpriced: shown as 0 it would
    read as free, which is what a run priced at 0 is."""
    client, alpha = instance
    beta = make_routine(slug="beta")
    for d, usage in ((alpha, {"in": 500, "out": 50, "cost": 0.0, "notional": 1.25}),
                     (alpha, {"in": 10, "out": 5, "cost": 0.0, "notional": 0.0}),
                     (beta, {"in": 10, "out": 5, "cached_in": 9000, "cache_write": 700})):
        ts = f"20260712-07000{len(list(d.glob('runs/*')))}"
        mk_run(d, ts, "finished", usage=usage)
    stats = _stats(client)
    assert list(stats["by_routine"]) == ["beta", "alpha"]
    spent = {slug: (row["tokens_cached"], row["tokens_cache_write"], row["notional"],
                    row["unpriced_runs"]) for slug, row in stats["by_routine"].items()}
    assert spent == {"beta": (9000, 700, 0.0, 1), "alpha": (0, 0, 1.25, 0)}
    totals = stats["totals"]
    assert (totals["notional"], totals["unpriced_runs"], totals["cost"]) == (1.25, 1, 0.0)
    assert (totals["tokens_cached"], totals["tokens_cache_write"]) == (9000, 700)


def test_the_months_are_read_from_the_stream_that_outlives_the_runs(instance):
    client, d = instance
    row = {"routine": "alpha", "depth": 0, "ts": "2026-07-10T08:00:00+00:00"}
    write_usage_stream(d.parent, [
        {**row, "run_id": "alpha:1", "tokens": 100, "volume": 1000, "notional_cost": 0.5},
        {**row, "run_id": "alpha:2", "tokens": 20, "volume": 20}])
    monthly = _stats(client)["monthly"]
    assert monthly["months"] == ["2026-07"]
    cell = monthly["by_routine"]["alpha"]["2026-07"]
    assert (cell["runs"], cell["volume"], cell["notional"], cell["unpriced_runs"]) == (
        2, 1020, 0.5, 1)


def test_the_util_calls_and_the_compression_ride_the_same_answer(instance):
    client, d = instance
    ts = "2026-07-15T10:00:00+00:00"
    write_usage_stream(d.parent, [{
        "routine": "alpha", "run_id": "alpha:x", "ts": ts,
        "utils": {"fetch": {"ok": 2, "denied": 1}},
        "compression": {"applied": 2, "fallback": 1, "skipped": 9, "tokens_saved": 640,
                        "ms": 250.0}}])
    stats = _stats(client)
    [util] = stats["utils"]["utils"]
    assert (util["name"], util["executed"], util["ok"], util["denied"]) == ("fetch", 2, 2, 1)
    assert util["in_library"] is False
    assert {"created", "revised", "first_executed", "last_executed", "usage_error", "rejected",
            "missing"} <= set(util)
    compression = stats["compression"]
    [row] = compression["rows"]
    assert (row["routine"], row["applied"], row["fallback"], row["tokens_saved"]) == (
        "alpha", 2, 1, 640)
    assert (row["candidates"], row["attempts"], row["seconds"]) == (12, 3, 0.2)
    assert "mode" not in row                             # the engine's own behaviour, no setting
    assert (compression["records"], compression["since"]) == (1, ts)
    assert compression["totals"]["tokens_saved"] == 640
