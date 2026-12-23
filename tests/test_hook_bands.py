"""WHICH BAND a hook-stream recipient falls into (`hooks/hookwho.band`), and the banded fold the
Messages page's panel renders from it.

The operator, 2026-12-23: the panel was *"super confusing as a simple list"*. Ordered by weight
alone the fold was 75 rows on the live instance — two queues a PERSON drains, 32 routines the
fleet still holds, and 41 recipients it no longer has (a retired routine, a finished conversation
run: 1,391 rows nothing will ever read), all interleaved. One list was answering three questions
at once, and the band is what separates them.

Its own module because the band is its own rule: `test_hook_activity.py` tests the two windowed
readings and is near the house size bar. Every row here is written through the REAL writers, so
the fold meets the shapes the system appends.
"""

from helpers import tmp_server
from rsched.hooks import hookwho, reportproj, store
from rsched.readmodels import hook_activity, memo
from servers import authed_client, make_test_server


def _inject(server, *, run_id="alpha:20261122-090000", turn=4, routine="alpha") -> None:
    store.record_injection(server.routines_home, run_id=run_id, turn=turn, via="web",
                           text="look at the gate", routine=routine)
    memo.reset()


# ---- the rule itself ----------------------------------------------------------------------

def test_the_two_human_queues_are_their_own_band():
    """Triage and the operator name work for a PERSON, so they are never folded in with the
    routines: they are the only rows on this panel somebody has to act on.
    """
    assert hookwho.band(hookwho.TRIAGE, {"alpha"}) == hookwho.QUEUE_BAND
    assert hookwho.band(hookwho.OPERATOR, {"alpha"}) == hookwho.QUEUE_BAND


def test_a_recipient_the_fleet_no_longer_holds_is_gone():
    assert hookwho.band("ghost", {"alpha"}) == hookwho.GONE_BAND
    assert hookwho.band("alpha", {"alpha"}) == hookwho.LIVE_BAND


def test_without_a_fleet_nothing_is_judged_gone():
    """`installed` is the CALLER's knowledge. An empty one means the caller has not said what the
    fleet is — never that the fleet is empty — so every non-queue recipient reads `live` rather
    than the whole panel declaring itself dead.
    """
    assert hookwho.band("ghost", set()) == hookwho.LIVE_BAND
    assert hookwho.band("ghost") == hookwho.LIVE_BAND


# ---- the fold that serves it --------------------------------------------------------------

def test_the_fold_bands_every_recipient_and_counts_each_band(tmp_path):
    server = tmp_server(tmp_path)
    _inject(server)
    _inject(server, run_id="ghost:20261122-090000", turn=4, routine="ghost")
    reportproj.filed(server.routines_home, report_id="R1", routine="alpha",
                     run_id="alpha:20261122-090000", title="t", detail="d")
    memo.reset()

    whole = hook_activity.whole_stream(server, {"alpha"})
    rows = {row["recipient"]: row for row in whole["rows"]}

    assert rows["triage"]["band"] == hookwho.QUEUE_BAND
    assert rows["alpha"]["band"] == hookwho.LIVE_BAND
    assert rows["ghost"]["band"] == hookwho.GONE_BAND
    assert whole["bands"] == {"queue": {"recipients": 1, "rows": 1},
                              "live": {"recipients": 1, "rows": 1},
                              "gone": {"recipients": 1, "rows": 1}}
    # the banding changes no attribution: every row is still accounted for
    assert whole["covered"] == whole["total"] == 3


def test_a_fleet_change_is_not_served_from_the_streams_memo(tmp_path):
    """The fold is memoized on the STREAM's fingerprint, and the fleet is not a file it stats —
    so the fleet joins the key. Without that, a routine deleted between two requests would keep
    reading `live` until the stream next changed, and a deleted routine is exactly what stops
    appending to it.
    """
    server = tmp_server(tmp_path)
    _inject(server)
    memo.reset()

    assert hook_activity.whole_stream(server, {"alpha"})["rows"][0]["band"] == hookwho.LIVE_BAND
    # the same unchanged stream, read against a fleet that no longer holds alpha
    assert hook_activity.whole_stream(server, {"beta"})["rows"][0]["band"] == hookwho.GONE_BAND


def test_the_route_serves_the_bands(tmp_path, make_routine):
    """What the panel actually receives: the route passes the fleet (`registry.scan`), so a
    reader of the served payload can tell a live routine from a dead recipient.

    Both ends are seeded — a routine the home really holds and one it does not — because that
    is the only shape that can fail. Served with no fleet at all, `band` is documented to judge
    NOTHING (an empty `installed` means the caller has not said what the fleet is), so a payload
    built from one ghost alone would read `live` and look exactly as correct.
    """
    make_routine("alpha")                 # a routine this home really holds
    server = make_test_server(tmp_path)
    _inject(server)                                                   # alpha's own run
    _inject(server, run_id="ghost:20261122-090000", routine="ghost")  # a run of nothing
    memo.reset()
    with authed_client(server) as client:
        payload = client.get("/api/hook-activity").json()

    bands = payload["whole_stream"]["bands"]
    assert set(bands) == {"queue", "live", "gone"}
    assert all({"recipients", "rows"} == set(b) for b in bands.values())
    rows = {row["recipient"]: row["band"] for row in payload["whole_stream"]["rows"]}
    assert rows == {"alpha": "live", "ghost": "gone"}
    assert bands["live"] == {"recipients": 1, "rows": 1}
    assert bands["gone"] == {"recipients": 1, "rows": 1}
