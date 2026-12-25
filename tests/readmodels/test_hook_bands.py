"""WHICH BAND a hook-stream recipient falls into (`readmodels/hook_recipients.band`), and the banded fold the
Messages page's panel renders from it — the operator's *"super confusing as a simple list"*
(2026-12-23), where the fold was 75 rows ordered by weight alone: two queues a PERSON drains, 32
routines the fleet still holds and 41 recipients it no longer has (1,391 rows nothing will ever
read), all interleaved. Its own module because the band is its own rule, and every row here is
written through the REAL writers so the fold meets the shapes the system appends.
"""

from helpers import tmp_server
from rsched.core import memo
from rsched.hooks import mirror
from rsched.messages.reports import ledger
from rsched.readmodels import hook_activity, hook_recipients
from servers import authed_client, make_test_server


def _inject(server, *, run_id="alpha:20261122-090000", turn=4, routine="alpha") -> None:
    mirror.record_injection(server.routines_home, run_id=run_id, turn=turn, via="web",
                            text="look at the gate", routine=routine)
    memo.reset()


# ---- the rule itself ----------------------------------------------------------------------

def test_the_two_human_queues_are_their_own_band():
    """Triage and the operator name work for a PERSON, so they are never folded in with the
    routines: they are the only rows on this panel somebody has to act on.
    """
    assert hook_recipients.band(hook_recipients.TRIAGE, {"alpha"}) == hook_recipients.QUEUE_BAND
    assert hook_recipients.band(hook_recipients.OPERATOR, {"alpha"}) == hook_recipients.QUEUE_BAND


def test_a_recipient_the_fleet_no_longer_holds_is_gone():
    assert hook_recipients.band("ghost", {"alpha"}) == hook_recipients.GONE_BAND
    assert hook_recipients.band("alpha", {"alpha"}) == hook_recipients.LIVE_BAND


def test_without_a_fleet_nothing_is_judged_gone():
    """`installed` is the CALLER's knowledge. An empty one means the caller has not said what the
    fleet is — never that the fleet is empty — so every non-queue recipient reads `live` rather
    than the whole panel declaring itself dead.
    """
    assert hook_recipients.band("ghost", set()) == hook_recipients.LIVE_BAND
    assert hook_recipients.band("ghost") == hook_recipients.LIVE_BAND


# ---- the fold that serves it --------------------------------------------------------------

def test_the_fold_bands_every_recipient_and_counts_each_band(tmp_path):
    server = tmp_server(tmp_path)
    _inject(server)
    _inject(server, run_id="ghost:20261122-090000", turn=4, routine="ghost")
    ledger.filed(server.routines_home, report_id="R1", routine="alpha",
                     run_id="alpha:20261122-090000", title="t", detail="d")
    memo.reset()

    whole = hook_activity.whole_stream(server, {"alpha"})
    rows = {row["recipient"]: row for row in whole["rows"]}

    assert rows["triage"]["band"] == hook_recipients.QUEUE_BAND
    assert rows["alpha"]["band"] == hook_recipients.LIVE_BAND
    assert rows["ghost"]["band"] == hook_recipients.GONE_BAND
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

    assert hook_activity.whole_stream(server, {"alpha"})["rows"][0]["band"] == hook_recipients.LIVE_BAND
    # the same unchanged stream, read against a fleet that no longer holds alpha
    assert hook_activity.whole_stream(server, {"beta"})["rows"][0]["band"] == hook_recipients.GONE_BAND


def test_the_route_serves_the_bands(tmp_path, make_routine):
    """What the panel actually receives: the route passes the fleet (`registry.scan`), so a reader
    of the served payload can tell a live routine from a dead recipient. Both ends are seeded —
    a routine the home really holds and one it does not — because that is the only shape that can
    fail: with no fleet at all `band` judges NOTHING by design, so a payload built from one ghost
    alone would read `live` and look exactly as correct.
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
