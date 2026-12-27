"""The run gate's history: every run row carries the verdict that decided its fire."""

import pytest

from rsched.core.paths import atomic_write_json
from run_builders import mk_run
from servers import authed_client, make_test_server

SKIP_TS, RUN_TS = "20261023-030000", "20261023-150000"

# A skipped fire's gate.json as admission writes it: the fire's reason, every check's answer,
# the decision and the merged reason — plus the `fingerprints` block, which is the gate's own
# baseline bookkeeping and no reader's business.
SKIPPED_GATE = {
    "version": 1,
    "fire_reason": "schedule",
    "run_id": f"gater:{SKIP_TS}",
    "checks": [
        {"id": "inbox", "kind": "inbox", "work": False, "reason": "no new mail since 0a1b2c"},
        {"id": "script", "kind": "script", "work": False, "reason": "nothing due"},
    ],
    "fingerprints": {"inbox": "0a1b2c"},
    "decision": "skip",
    "reason": "no new mail since 0a1b2c \u00b7 nothing due",
}

ADMITTED_GATE = {
    "version": 1,
    "fire_reason": "schedule",
    "run_id": f"gater:{RUN_TS}",
    "checks": [{"id": "inbox", "kind": "inbox", "work": True, "reason": "3 new messages"}],
    "decision": "run",
    "reason": "3 new messages",
}


@pytest.fixture
def gated(tmp_path, make_routine):
    """A routine with two fires on disk: one the gate SKIPPED, one it admitted."""
    make_routine(slug="gater")
    d = tmp_path / "routines" / "gater"
    mk_run(d, SKIP_TS, "finished", outcome="skipped",
           summary="Run gate skipped: no new mail since 0a1b2c")
    atomic_write_json(d / "runs" / SKIP_TS / "gate.json", SKIPPED_GATE)
    mk_run(d, RUN_TS, "finished", outcome="ok", summary="did the thing")
    atomic_write_json(d / "runs" / RUN_TS / "gate.json", ADMITTED_GATE)
    with authed_client(make_test_server(tmp_path)) as c:
        yield c


def _rows(client):
    r = client.get("/api/routines/gater")
    assert r.status_code == 200, r.text
    return {row["ts"]: row for row in r.json()["runs"]}


def test_a_skipped_fires_verdict_rides_its_own_run_row(gated):
    """The row says which fires did not run, and the check that decided it."""
    gate = _rows(gated)[SKIP_TS]["gate"]
    assert gate["decision"] == "skip"
    assert gate["fire_reason"] == "schedule"
    assert gate["reason"] == "no new mail since 0a1b2c \u00b7 nothing due"
    assert [(c["id"], c["kind"], c["work"], c["reason"]) for c in gate["checks"]] == [
        ("inbox", "inbox", False, "no new mail since 0a1b2c"),
        ("script", "script", False, "nothing due"),
    ]


def test_an_admitted_fires_verdict_says_which_check_found_the_work(gated):
    """The row says why a fire became a run at all."""
    gate = _rows(gated)[RUN_TS]["gate"]
    assert gate["decision"] == "run"
    assert gate["reason"] == "3 new messages"
    assert [c["work"] for c in gate["checks"]] == [True]


def test_a_fire_no_gate_judged_carries_no_verdict(tmp_path, make_routine):
    """`gate` is None, not an empty verdict: a gate that never ran must not render as one that
    found nothing."""
    make_routine(slug="plain")
    mk_run(tmp_path / "routines" / "plain", RUN_TS, "finished", outcome="ok")
    with authed_client(make_test_server(tmp_path)) as c:
        assert _rows_for(c, "plain")[RUN_TS]["gate"] is None


def _rows_for(client, slug):
    r = client.get(f"/api/routines/{slug}")
    assert r.status_code == 200, r.text
    return {row["ts"]: row for row in r.json()["runs"]}


def test_the_verdict_is_bounded_and_leaks_no_gate_bookkeeping(gated):
    """`fingerprints` is the gate's own baseline, meaningless to a reader and unbounded in width,
    so only the named fields cross the wire.

    `elapsed_s` is among them because this projection is the only way a reader reaches what a
    check COST, and a check nearing the gate's deadline is invisible in every other field it
    carries (D350). It is None for a fire recorded before the kit timed its checks.
    """
    gate = _rows(gated)[SKIP_TS]["gate"]
    assert set(gate) == {"decision", "fire_reason", "reason", "checks", "source", "rejected"}
    assert set(gate["checks"][0]) == {"id", "kind", "work", "unknown", "reason", "elapsed_s"}


def test_a_check_that_could_not_be_read_says_so_rather_than_reading_as_work(gated, tmp_path):
    """An unreadable check admits the fire by default. Without its `unknown` mark, admission by
    ignorance reads the same as admission by work."""
    d = tmp_path / "routines" / "gater"
    atomic_write_json(d / "runs" / RUN_TS / "gate.json", {
        **ADMITTED_GATE,
        "checks": [{"id": "issues", "kind": "http", "work": True, "unknown": True,
                    "reason": "could not check — HTTP 422"}]})
    check = _rows(gated)[RUN_TS]["gate"]["checks"][0]
    assert check["work"] is True and check["unknown"] is True
    assert _rows(gated)[SKIP_TS]["gate"]["checks"][0]["unknown"] is False


def test_the_resume_window_each_run_row_already_carried_is_untouched(gated):
    """The verdict is ADDED to the row `run_view.rows.run_row` builds."""
    row = _rows(gated)[RUN_TS]
    assert {"run_id", "ts", "state", "summary", "turn", "usage", "elapsed_s", "window"} <= set(row)
    assert row["window"] is None
    assert row["summary"] == "did the thing"
