"""`GET /api/changes/{slug}/cost`: what a run of this routine typically costs, the figure a budget is
set in.
"""

from __future__ import annotations

from helpers import measured_run, write_usage_stream

SLUG = "costr"


def test_the_typical_run_is_judged_by_the_recent_ones_alone(api_client, make_routine):
    """A routine soon stops resembling its old runs, so the answer says how many it covers."""
    client, tmp = api_client
    make_routine(slug=SLUG)
    write_usage_stream(tmp / "routines", [
        measured_run(i, slug=SLUG, volume=40_000_000 if i < 6 else 4_000_000)
        for i in range(1, 21)])
    body = client.get(f"/api/changes/{SLUG}/cost").json()
    assert (body["slug"], body["runs"]) == (SLUG, 20)
    assert body["typical"]["volume_median"] == 4_000_000
    assert body["typical"]["runs"] == body["typical_window"] < 20
    assert {"baseline", "recent", "trend"} <= set(body)


def test_an_unknown_routine_has_no_profile(api_client):
    client, _ = api_client
    assert client.get("/api/changes/nosuchroutine/cost").status_code == 404
