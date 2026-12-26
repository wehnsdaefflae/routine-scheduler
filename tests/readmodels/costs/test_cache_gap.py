"""What the gap between two fires costs: the prompt cache the provider dropped meanwhile, re-written
by the next fire's first turn. A bill of its own, read off each retained transcript's head."""

import json
import shutil

from helpers import stats_server
from rsched.core import memo
from rsched.readmodels.costs import cache_gap as cache_gap_module
from rsched.readmodels.costs.cache_gap import cache_gap
from rsched.runs.transcript import open_bytes

# in, out, cache_read, cache_write (USD per million tokens)
RATES = [5.0, 25.0, 0.5, 6.25]


def _prices(server, key="proxy|m", rates=RATES):
    control = server.routines_home / ".control"
    control.mkdir(parents=True, exist_ok=True)
    (control / "model-prices.json").write_text(
        json.dumps({"fetched": "2026-10-24T19:01:24+00:00", "rows": {key: {"rates": rates}}}),
        encoding="utf-8")


def _fire(server, slug, ts, usage, *, lead=0):
    """One retained run dir whose transcript's head carries `usage` on its first metered turn."""
    d = server.routines_home / slug / "runs" / ts
    d.mkdir(parents=True, exist_ok=True)
    events = [{"type": "boot", "payload": {}} for _ in range(lead)]
    events.append({"ts": f"{ts[:4]}-01-01T00:00:00+00:00", "type": "assistant_action",
                   "payload": {"kind": "read_file"}, "turn": 1, "usage": usage})
    events.append({"ts": f"{ts[:4]}-01-01T00:01:00+00:00", "type": "assistant_action",
                   "payload": {"kind": "finish"}, "turn": 2,
                   "usage": {"in": 2, "out": 9, "cached_in": 99999, "model": "proxy/m"}})
    (d / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


def test_a_cold_fire_costs_what_writing_the_prefix_costs_above_reading_it(tmp_path):
    """Cache writes and no reads on the first turn: 53992 tokens at 6.25 - 0.5 dollars a million."""
    server = stats_server(tmp_path)
    _prices(server)
    _fire(server, "alpha", "20261025-140002",
          {"in": 2, "out": 258, "cache_write": 53992, "notional": 0.34391, "model": "proxy/m"})

    out = cache_gap(server)
    row = out["by_routine"]["alpha"]
    assert (row["fires"], row["cold"], row["warm"], row["nocache"]) == (1, 1, 0, 0)
    assert row["cold_tokens"] == 53992
    assert row["premium_usd"] == 0.310454
    assert row["per_cold_fire"] == 0.310454
    assert row["last_cold"] == "20261025-140002"
    assert row["warm_read_share"] is None        # no warm fire to read a share from
    assert out["totals"]["premium_usd"] == 0.310454
    assert out["rows"] == 1


def test_a_warm_fire_and_an_uncached_one_are_told_apart_and_neither_is_billed(tmp_path):
    """A first turn with reads is warm; one with no cache traffic at all is counted apart, since
    absence is not a hit."""
    server = stats_server(tmp_path)
    _prices(server)
    _fire(server, "warm", "20261020-100000",
          {"in": 2, "out": 30, "cached_in": 40000, "cache_write": 8000, "model": "proxy/m"})
    _fire(server, "none", "20261020-110000", {"in": 9000, "out": 30, "model": "proxy/m"})

    out = cache_gap(server)
    warm = out["by_routine"]["warm"]
    assert (warm["cold"], warm["warm"], warm["nocache"]) == (0, 1, 0)
    assert warm["premium_usd"] == 0.0
    assert warm["warm_read_tokens"] == 40000 and warm["warm_write_tokens"] == 8000
    assert warm["warm_read_share"] == 0.8333
    bare = out["by_routine"]["none"]
    assert (bare["cold"], bare["warm"], bare["nocache"]) == (0, 0, 1)
    assert bare["premium_usd"] == 0.0
    assert out["totals"]["cold"] == 0


def test_what_a_run_writes_later_is_no_part_of_the_gap(tmp_path):
    """The gap is read off the first metered turn alone: a cache that collapses inside the run is the
    run's own bill, and this fire stays warm."""
    server = stats_server(tmp_path)
    _prices(server)
    _fire(server, "alpha", "20261025-140002",
          {"in": 2, "out": 30, "cached_in": 40000, "cache_write": 100, "model": "proxy/m"})
    path = server.routines_home / "alpha" / "runs" / "20261025-140002" / "transcript.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "assistant_action", "turn": 3,
                             "usage": {"in": 2, "cache_write": 900_000, "model": "proxy/m"}}))
    row = cache_gap(server)["by_routine"]["alpha"]
    assert (row["warm"], row["cold"], row["premium_usd"]) == (1, 0, 0.0)
    assert row["warm_write_tokens"] == 100


def test_a_cold_fire_nobody_priced_is_counted_and_never_estimated(tmp_path):
    """It adds nothing to the premium, and `unpriced` says so beside it."""
    server = stats_server(tmp_path)
    _prices(server, key="other|x")
    _fire(server, "alpha", "20261025-140002",
          {"in": 2, "out": 258, "cache_write": 53992, "model": "proxy/m"})

    row = cache_gap(server)["by_routine"]["alpha"]
    assert (row["cold"], row["unpriced"], row["premium_usd"]) == (1, 1, 0.0)


def test_the_premium_per_cold_fire_is_read_off_the_priced_ones(tmp_path):
    """Counting an unpriced fire in the divisor would halve what a cold fire costs; `priced_cold`
    says how many the figure rests on."""
    server = stats_server(tmp_path)
    _prices(server)
    for ts, model in (("20261025-140002", "proxy/m"), ("20261026-140002", "proxy/unlisted")):
        _fire(server, "alpha", ts,
              {"in": 2, "out": 258, "cache_write": 53992, "model": model})
    out = cache_gap(server)
    for row in (out["by_routine"]["alpha"], out["totals"]):
        assert (row["cold"], row["unpriced"], row["priced_cold"]) == (2, 1, 1)
        assert row["per_cold_fire"] == row["premium_usd"] == 0.310454


def test_the_dearest_routine_leads_and_an_unreadable_fire_still_counts(tmp_path):
    """A run with no metered turn is still a fire, carried as undetermined."""
    server = stats_server(tmp_path)
    _prices(server)
    _fire(server, "small", "20261025-010000",
          {"in": 2, "out": 10, "cache_write": 10000, "model": "proxy/m"})
    _fire(server, "big", "20261025-020000",
          {"in": 2, "out": 10, "cache_write": 600000, "model": "proxy/m"})
    empty = server.routines_home / "quiet" / "runs" / "20261025-030000"
    empty.mkdir(parents=True)
    (empty / "transcript.jsonl").write_text('{"type": "boot", "payload": {}}\n',
                                            encoding="utf-8")

    out = cache_gap(server)
    assert list(out["by_routine"])[:2] == ["big", "small"]
    assert out["by_routine"]["quiet"]["undetermined"] == 1
    assert out["by_routine"]["quiet"]["cold"] == 0
    assert out["totals"]["fires"] == 3
    assert out["totals"]["undetermined"] == 1


def test_the_first_metered_turn_is_found_past_the_lines_before_it(tmp_path):
    """The first row carrying usage is the first turn, whatever the transcript opens with."""
    server = stats_server(tmp_path)
    _prices(server)
    _fire(server, "alpha", "20261025-140002",
          {"in": 2, "out": 10, "cache_write": 20000, "model": "proxy/m"}, lead=3)

    row = cache_gap(server)["by_routine"]["alpha"]
    assert (row["cold"], row["cold_tokens"]) == (1, 20000)


def test_a_first_turn_far_down_the_head_is_still_found(tmp_path):
    """Injections, errors and answers push it down, most of all for the routines with inbox traffic;
    a tight window would drop exactly those."""
    server = stats_server(tmp_path)
    _prices(server)
    _fire(server, "chatty", "20261025-140002",
          {"in": 2, "out": 258, "cache_write": 53992, "model": "proxy/m"}, lead=40)

    out = cache_gap(server)
    row = out["by_routine"]["chatty"]
    assert (row["fires"], row["cold"], row["undetermined"]) == (1, 1, 0)
    assert row["premium_usd"] == 0.310454


def test_a_fire_that_cannot_be_read_stays_in_the_denominator(tmp_path):
    """Dropping it would make a partial measurement read as a complete one, and the cold share would
    exclude its own failures."""
    server = stats_server(tmp_path)
    _prices(server)
    noise = server.routines_home / "noisy" / "runs" / "20261025-010000"
    noise.mkdir(parents=True)
    (noise / "transcript.jsonl").write_text(
        "".join(json.dumps({"type": "user_injection", "payload": {}}) + "\n"
                for _ in range(600)), encoding="utf-8")
    bare = server.routines_home / "noisy" / "runs" / "20261025-020000"
    bare.mkdir(parents=True)          # a run dir with no transcript at all

    row = cache_gap(server)["by_routine"]["noisy"]
    assert (row["fires"], row["undetermined"]) == (2, 2)
    assert (row["cold"], row["warm"], row["nocache"]) == (0, 0, 0)
    assert row["premium_usd"] == 0.0
    assert cache_gap(server)["totals"]["undetermined"] == 2


def test_a_turn_one_without_a_model_is_classified_and_left_unpriced(tmp_path):
    """The cache's state is plain from the token counts; the price is not."""
    server = stats_server(tmp_path)
    _prices(server)
    d = server.routines_home / "old" / "runs" / "20260717-040002"
    d.mkdir(parents=True)
    (d / "transcript.jsonl").write_text(json.dumps(
        {"ts": "2026-07-17T04:00:02+00:00", "type": "assistant_action", "turn": 1,
         "payload": {"kind": "read_file"}, "usage": {"in": 2, "out": 153,
                                                     "cache_write": 19304}}) + "\n",
        encoding="utf-8")

    row = cache_gap(server)["by_routine"]["old"]
    assert (row["fires"], row["cold"], row["undetermined"]) == (1, 1, 0)
    assert row["cold_tokens"] == 19304
    assert (row["unpriced"], row["premium_usd"]) == (1, 0.0)


def test_a_transcript_is_read_once_however_many_runs_are_retained(tmp_path, monkeypatch):
    """More runs than the shared memo has room for: a second read opens no transcript, leaves the
    other views' entries alone, and forgets the runs retention removed."""
    monkeypatch.setattr(memo, "_MAX_ENTRIES", 4)
    server = stats_server(tmp_path)
    _prices(server)
    for n in range(8):
        _fire(server, "alpha", f"2026102{n}-140002",
              {"in": 2, "out": 10, "cache_write": 1000, "model": "proxy/m"})
    opened = []
    monkeypatch.setattr(cache_gap_module, "open_bytes",
                        lambda path: opened.append(path) or open_bytes(path))
    neighbour = tmp_path / "neighbour"
    computed = []
    for _ in range(2):
        memo.memoized("neighbour", [neighbour], lambda: computed.append(1))
        assert cache_gap(server)["totals"]["cold"] == 8
    assert len(opened) == 8
    assert len(computed) == 1

    shutil.rmtree(server.routines_home / "alpha" / "runs" / "20261020-140002")
    assert cache_gap(server)["totals"]["cold"] == 7
    assert len(cache_gap_module._FIRST_USAGE[str(server.routines_home)]) == 7


def test_the_stats_route_serves_the_gap(api_client, make_routine):
    """One payload for the Stats page, rather than a surface beside it."""
    c, tmp = api_client
    make_routine(slug="alpha")
    control = tmp / "routines" / ".control"
    control.mkdir(parents=True, exist_ok=True)
    (control / "model-prices.json").write_text(
        json.dumps({"rows": {"proxy|m": {"rates": RATES}}}), encoding="utf-8")
    run = tmp / "routines" / "alpha" / "runs" / "20261025-140002"
    run.mkdir(parents=True, exist_ok=True)
    (run / "transcript.jsonl").write_text(json.dumps(
        {"type": "assistant_action", "payload": {"kind": "read_file"}, "turn": 1,
         "usage": {"in": 2, "out": 258, "cache_write": 53992, "model": "proxy/m"}}) + "\n",
        encoding="utf-8")

    r = c.get("/api/stats")
    assert r.status_code == 200
    gap = r.json()["cache_gap"]
    assert gap["by_routine"]["alpha"]["cold"] == 1
    assert gap["by_routine"]["alpha"]["premium_usd"] == 0.310454
