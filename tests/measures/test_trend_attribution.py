"""Whose regression is it, this routine's or the host's? A flagged routine is compared with the
others that ran in the same window: most of them degrading is a finding about the host that names
no routine, none of them is the routine's own, and too few to compare is said rather than guessed."""

from __future__ import annotations

import json

from rsched.health.log import log_health_event
from rsched.measures.regression import REGRESSION_WINDOW
from rsched.measures.trend_attribution import (
    HOST_MIN_PEERS,
    HOST_SHARE,
    attribute,
    event_payload,
)

CHEAP = 1_000_000
DEAR = 20_000_000          # 20× CHEAP: clears BALLOON_RATIO and VOLUME_FLOOR together


def _day(n: int) -> str:
    """One stamp per day, with an offset — `ids.now_iso` writes local time with one."""
    return f"2026-09-{n:02d}T02:00:00+02:00"


def _run(slug: str, day: int, *, status: str = "ok", turns: int = 10,
         volume: int | None = CHEAP) -> dict:
    return {"routine": slug, "run_id": f"{slug}:2026092{day % 10}-0200{day:02d}",
            "ts": _day(day), "status": status, "turns": turns, "volume": volume, "depth": 0}


def _series(slug: str, days: list[int], **kw) -> list[dict]:
    return [_run(slug, d, **kw) for d in days]


# The subject: five cheap runs on days 1-5, five dear ones on days 11-15. Its flagged window
# is therefore the span 11→15, and that span is what every peer is judged over.
BASELINE_DAYS = [1, 2, 3, 4, 5]

WINDOW_DAYS = [11, 12, 13, 14, 15]

PEER_BEFORE = [6, 7, 8]            # ≥ MIN_RUNS of baseline, all before the span

PEER_INSIDE = [11, 12, 13]         # ≥ MIN_RUNS inside the span


def _subject(slug: str = "subject") -> list[dict]:
    return _series(slug, BASELINE_DAYS, volume=CHEAP) + _series(slug, WINDOW_DAYS, volume=DEAR)


def _peer(slug: str, *, degrades: bool) -> list[dict]:
    return (_series(slug, PEER_BEFORE, volume=CHEAP)
            + _series(slug, PEER_INSIDE, volume=DEAR if degrades else CHEAP))


def _fleet(degrading: int, steady: int, *, subject: str = "subject") -> list[dict]:
    runs = _subject(subject)
    for i in range(degrading):
        runs += _peer(f"degrader{i}", degrades=True)
    for i in range(steady):
        runs += _peer(f"steady{i}", degrades=False)
    return runs


def _attribute(degrading: int, steady: int, subject: str = "subject") -> dict:
    fleet = _fleet(degrading, steady, subject=subject)
    own = [r for r in fleet if r["routine"] == subject]
    return attribute(fleet, own, subject)


def _trend_verdict() -> dict:
    """What `regression.recent_trend` hands the emitter for the subject above."""
    return {"evaluated": True, "flagged": True, "window": REGRESSION_WINDOW,
            "reasons": [(f"median volume ballooned {CHEAP:,.0f} → {DEAR:,.0f} "
                         "(≥2.7× and +2,000,000)")],
            "before": {"runs": 5, "fail_rate": 0.0, "turns_median": 10,
                       "volume_median": CHEAP},
            "after": {"runs": 5, "fail_rate": 0.0, "turns_median": 10,
                      "volume_median": DEAR}}


def test_a_degradation_shared_by_the_fleet_is_a_host_condition():
    """Three other routines degraded in the same window, so the finding is about the host and does
    not pin the outage on whichever routine's run happened to read it."""
    att = _attribute(degrading=3, steady=1)
    assert att["scope"] == "host", att
    assert att["peers_compared"] == 4 and att["peers_degraded"] == 3
    assert att["share"] == 0.75
    # the wording the operator reads: about the host, not about a routine
    assert att["sentence"].startswith("host-wide:")
    assert "not one routine's regression" in att["sentence"]
    assert sorted(att["degraded_names"]) == ["degrader0", "degrader1", "degrader2", "subject"]


def test_a_host_finding_names_no_routine_at_all():
    """An instance fact carries no routine, and the reading that found it stays in the row."""
    att = _attribute(degrading=3, steady=1)
    routine, detail, fields = event_payload("subject", _trend_verdict(), att)
    assert routine == ""
    assert fields["scope"] == "host"
    assert fields["detected_on"] == "subject"
    assert detail.startswith("host-wide:")
    assert "median volume ballooned" in detail       # the reading is still in the row
    assert len(detail) <= 500


def test_an_isolated_regression_names_its_routine():
    """A rule that named nobody would be worse than one that names the wrong routine."""
    att = _attribute(degrading=0, steady=4)
    assert att["scope"] == "routine", att
    assert att["peers_compared"] == 4 and att["peers_degraded"] == 0
    assert att["share"] == 0.0
    assert "this routine's own" in att["sentence"]
    routine, detail, fields = event_payload("subject", _trend_verdict(), att)
    assert routine == "subject"                      # the row still names it
    assert fields["scope"] == "routine"
    assert "median volume ballooned" in detail


def test_half_the_fleet_is_not_a_majority():
    """The bar is a strict majority."""
    att = _attribute(degrading=2, steady=2)
    assert att["share"] == HOST_SHARE == 0.5
    assert att["scope"] == "routine"


def test_too_few_comparable_routines_says_so():
    """The degradation is still reported under the routine it was measured on; only the claim about
    its cause is withheld."""
    att = _attribute(degrading=1, steady=0)
    assert att["peers_compared"] == 1 < HOST_MIN_PEERS
    assert att["scope"] == "unattributable", att
    assert "cannot attribute" in att["sentence"]
    assert "1 other routine" in att["sentence"]       # the N is in the words, not only a field
    routine, detail, fields = event_payload("subject", _trend_verdict(), att)
    # the reading is NOT suppressed: the degradation is real and still reported, under the
    # routine it was measured on — what is withheld is the claim about its cause.
    assert routine == "subject" and fields["scope"] == "unattributable"
    assert "median volume ballooned" in detail
    assert fields["peers_compared"] == 1


def test_a_routine_with_no_fleet_around_it_is_unattributable():
    """One routine's stream cannot tell a host from a recipe."""
    att = _attribute(degrading=0, steady=0)
    assert att["scope"] == "unattributable" and att["peers_compared"] == 0
    assert "no other routine" in att["sentence"]


def test_a_peer_needs_comparable_runs_on_both_sides_to_vote():
    """One run in the window, or no history before it, is no evidence."""
    fleet = _subject()
    fleet += _series("thin-inside", PEER_BEFORE, volume=CHEAP) + _series(
        "thin-inside", [11], volume=DEAR)                     # 1 run inside the span
    fleet += _series("no-baseline", PEER_INSIDE, volume=DEAR)  # nothing before the span
    fleet += _peer("real", degrades=True)
    own = [r for r in fleet if r["routine"] == "subject"]
    att = attribute(fleet, own, "subject")
    assert att["peers_compared"] == 1 and att["peers_degraded"] == 1
    assert att["scope"] == "unattributable", "two non-comparable peers must not vote"


def test_the_subject_is_never_its_own_peer():
    """The subject's own runs are the thing being attributed, not a vote about it."""
    att = _attribute(degrading=3, steady=1)
    assert "subject" not in att["compared_names"]
    assert att["peers_compared"] == len(att["compared_names"])


def test_an_unstamped_run_cannot_place_a_window():
    """A stamp that names no instant places nothing, so the subject is unattributable and never the
    host's."""
    own = _series("subject", BASELINE_DAYS, volume=CHEAP) + [
        {"routine": "subject", "run_id": "subject:x", "ts": "not a date", "status": "ok",
         "turns": 10, "volume": DEAR} for _ in range(REGRESSION_WINDOW)]
    att = attribute(own + _peer("degrader0", degrades=True), own, "subject")
    assert att["scope"] == "unattributable"


def test_one_host_condition_files_one_row_for_the_whole_fleet(tmp_path):
    """Three routines detecting one host condition file one finding, not three that name three
    routines."""
    home = tmp_path / "routines"
    (home / ".control").mkdir(parents=True)
    att = _attribute(degrading=3, steady=1)
    for slug in ("llmsectest-weekday", "library-sync", "folder-reorg"):
        routine, detail, fields = event_payload(slug, _trend_verdict(), att)
        log_health_event(home, "cost_trend_degraded", routine=routine,
                         run_id=f"{slug}:20260928-000003", detail=detail, **fields)
    rows = [json.loads(x) for x in
            (home / ".control" / "health-events.jsonl").read_text().splitlines()]
    assert len(rows) == 1, f"one host condition, {len(rows)} findings"
    assert rows[0]["routine"] == "" and rows[0]["scope"] == "host"
    assert rows[0]["detected_on"] == "llmsectest-weekday"


def test_two_routines_own_regressions_file_two_rows(tmp_path):
    """Only the host's row collapses; two routines' own regressions are two facts."""
    home = tmp_path / "routines"
    (home / ".control").mkdir(parents=True)
    att = _attribute(degrading=0, steady=4)
    for slug in ("alpha", "beta"):
        routine, detail, fields = event_payload(slug, _trend_verdict(), att)
        log_health_event(home, "cost_trend_degraded", routine=routine,
                         run_id=f"{slug}:r1", detail=detail, **fields)
    rows = [json.loads(x) for x in
            (home / ".control" / "health-events.jsonl").read_text().splitlines()]
    assert [r["routine"] for r in rows] == ["alpha", "beta"]
    assert {r["scope"] for r in rows} == {"routine"}
