"""The per-run cost profile's ROUTE (D163): `GET /api/changes/{slug}/cost`."""

from __future__ import annotations

from helpers import measured_run, write_usage_stream

SLUG = "costr"


def test_the_route_serves_the_per_run_cost_profile(api_client, make_routine):
    """The figure a budget is set in, over its recent runs — served under the reader's own
    keys."""
    client, tmp = api_client
    make_routine(slug=SLUG)
    write_usage_stream(tmp / "routines",
                       [measured_run(i, slug=SLUG, volume=4_000_000) for i in range(1, 6)])

    res = client.get(f"/api/changes/{SLUG}/cost")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["slug"] == SLUG
    assert body["runs"] == 5
    assert body["typical"]["volume_median"] == 4_000_000
    assert set(body) >= {"slug", "runs", "typical", "typical_window", "baseline", "recent",
                         "trend"}


def test_the_served_headline_is_bounded_to_recent_runs(api_client, make_routine):
    """The one way this surface can mislead is by answering for runs the routine no longer
    resembles: the served median covers its last `typical_window` runs and says how many."""
    client, tmp = api_client
    make_routine(slug=SLUG)
    old = [measured_run(i, slug=SLUG, volume=40_000_000) for i in range(1, 6)]
    recent = [measured_run(i, slug=SLUG, volume=4_000_000) for i in range(6, 21)]
    write_usage_stream(tmp / "routines", [*old, *recent])

    body = client.get(f"/api/changes/{SLUG}/cost").json()
    assert body["runs"] == 20
    assert body["typical"]["runs"] == body["typical_window"] < 20
    assert body["typical"]["volume_median"] == 4_000_000     # the dear old runs are outside


def test_an_unknown_routine_is_a_404(api_client):
    client, _tmp = api_client
    assert client.get("/api/changes/nosuchroutine/cost").status_code == 404
