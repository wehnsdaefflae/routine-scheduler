"""The weekly share of RECIPE changes whose both sides reached the minimum runs
(measures/changes/timeline.py, D263): pending changes are counted apart, other kinds of
change are not counted, and the fleet timeline carries the reading on every week."""

from __future__ import annotations

from rsched.measures.changes import timeline as ev

RECIPE = [{"kind": "recipe", "name": "", "from": "a", "to": "b"}]
RULE = [{"kind": "rule", "name": "r", "from": "a", "to": "b"}]


def _change(at, what, before, after, verdict="too few runs"):
    return {"at": at, "what": what, "runs_before": before, "runs_after": after,
            "verdict": verdict}


def test_a_week_counts_judgeable_pending_and_unjudgeable_recipe_changes_apart():
    per = {"a": [_change("2026-12-01T09:00:00+01:00", RECIPE, 3, 3, "improved"),
                 _change("2026-12-02T09:00:00+01:00", RECIPE + RULE, 1, 1),
                 _change("2026-12-03T09:00:00+01:00", RECIPE, 4, 1, "measuring"),
                 _change("2026-12-03T10:00:00+01:00", RULE, 5, 5, "improved")]}
    (row,) = ev.recipe_weeks(per).values()
    assert row == {"changes": 3, "judgeable": 1, "pending": 1, "share": 0.5}


def test_a_week_of_only_pending_changes_has_no_share_and_the_timeline_carries_every_week():
    per = {"a": [_change("2026-12-03T09:00:00+01:00", RECIPE, 4, 0, "measuring")]}
    timeline = [{"week": "2026-W49", "runs": 1}, {"week": "2026-W50", "runs": 0}]
    out = ev.with_recipe_weeks(timeline, per)
    assert out[0]["recipe"] == {"changes": 1, "judgeable": 0, "pending": 1, "share": None}
    assert out[1]["recipe"]["changes"] == 0 and out[1]["runs"] == 0
