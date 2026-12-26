"""The counters a resumed leg starts from: read back from the run's own status.json, and kept in it by
the queued status the runner writes just before the engine boots."""

from rsched.daemon.active_runs import queued_status
from rsched.engine.loop.history import prior_counters


def test_prior_counters_reseeds_histogram_and_integer_counters():
    status = {
        "utils": {"websearch": {"ok": 2}, "shell": {"ok": 1, "error": 1}},
        "asks_deferred": 3, "schema_retries": 2, "schema_forcefails": 1, "referrals": 4,
        # non-counter fields must be ignored (they have their own resume mechanism / no reseed)
        "usage": {"in": 10}, "turn": 9, "state": "finished",
    }
    got = prior_counters(status)
    assert got == {
        "util_stats": {"websearch": {"ok": 2}, "shell": {"ok": 1, "error": 1}},
        "asks_deferred": 3, "schema_retries": 2, "schema_forcefails": 1, "referrals": 4,
    }


def test_prior_counters_reseeds_the_stages_the_run_entered():
    """Stage coverage belongs to the run, not the leg: what the prior leg
    reported entered is where the resumed leg starts."""
    status = {"stages": {"declared": ["a", "b"], "entered": ["a"], "skipped": ["b"]}}
    assert prior_counters(status) == {"phases_entered": ["a"]}
    assert prior_counters({"stages": "nope"}) == {}
    assert prior_counters({"stages": {"entered": "a"}}) == {}


def test_prior_counters_deep_copies_util_cells():
    status = {"utils": {"x": {"ok": 1}}}
    got = prior_counters(status)
    got["util_stats"]["x"]["ok"] += 5          # mutating the live ctx value…
    assert status["utils"]["x"]["ok"] == 1     # …must not write back into the read status dict


def test_prior_counters_tolerates_missing_and_malformed():
    assert prior_counters({}) == {}
    # wrong types are skipped, not coerced (a bool is NOT a counter despite isinstance(bool,int))
    assert prior_counters({"utils": "nope", "asks_deferred": "3", "referrals": True}) == {}
    # an empty histogram contributes nothing (leaves ctx.util_stats at its default {})
    assert "util_stats" not in prior_counters({"utils": {}})
    # non-dict util cells are dropped, valid ones kept
    assert prior_counters({"utils": {"a": {"ok": 1}, "b": 5}}) == {"util_stats": {"a": {"ok": 1}}}



def test_queued_status_resume_preserves_prior_counters():
    prior = {
        "run_id": "r:1", "state": "finished", "turn": 60, "usage": {"in": 99, "out": 88},
        "utils": {"routine-runs": {"ok": 3}, "dir-tree": {"ok": 2}, "shell": {"ok": 2}},
        "asks_deferred": 1, "schema_retries": 2, "schema_forcefails": 0, "referrals": 1,
    }
    got = queued_status("r:1", "20260721-000000", prior)
    # transient run-state fields are reset for the new leg…
    assert got["state"] == "queued" and got["turn"] == 0 and got["usage"] == {"in": 0, "out": 0}
    # …but the cumulative telemetry the reseed depends on survives untouched.
    assert got["utils"] == prior["utils"]
    for k in ("asks_deferred", "schema_retries", "schema_forcefails", "referrals"):
        assert got[k] == prior[k]


def test_queued_status_fresh_run_carries_no_prior():
    got = queued_status("r:1", "20260721-000000")           # prior=None -> fresh run
    assert got["state"] == "queued" and got["turn"] == 0
    assert "utils" not in got and "asks_deferred" not in got


def test_queued_status_roundtrip_does_not_defeat_reseed():
    # The regression guard: reseeding from the RESUME queued write must yield exactly what
    # reseeding from the prior leg's own final status would have — i.e. the write is lossless.
    leg1 = {
        "run_id": "r:1", "state": "finished", "turn": 60,
        "utils": {"websearch": {"ok": 2}, "shell": {"ok": 1, "error": 1}},
        "asks_deferred": 3, "schema_retries": 2, "schema_forcefails": 1, "referrals": 4,
    }
    queued = queued_status("r:1", "20260721-000000", leg1)
    assert prior_counters(queued) == prior_counters(leg1)
