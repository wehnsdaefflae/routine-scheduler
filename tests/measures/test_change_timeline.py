"""The weekly share of recipe changes that could be judged at all: a pending change is counted apart,
never as a failure, other kinds of change are not counted, and every week carries the reading."""

from __future__ import annotations

from rsched.measures.changes import timeline

RECIPE = [{"kind": "recipe", "name": "", "from": "a", "to": "b"}]

RULE = [{"kind": "rule", "name": "r", "from": "a", "to": "b"}]


def _change(at, what, before, after, verdict="too few runs"):
    return {"at": at, "what": what, "runs_before": before, "runs_after": after,
            "verdict": verdict}


def test_a_week_counts_judgeable_pending_and_unjudgeable_recipe_changes_apart():
    """The share is judgeable over settled, so a change still collecting its runs moves neither
    side."""
    per = {"a": [_change("2026-12-01T09:00:00+01:00", RECIPE, 3, 3, "improved"),
                 _change("2026-12-02T09:00:00+01:00", RECIPE + RULE, 1, 1),
                 _change("2026-12-03T09:00:00+01:00", RECIPE, 4, 1, "measuring"),
                 _change("2026-12-03T10:00:00+01:00", RULE, 5, 5, "improved")]}
    (row,) = timeline.recipe_weeks(per).values()
    assert row == {"changes": 3, "judgeable": 1, "pending": 1, "share": 0.5}


def test_a_week_of_only_pending_changes_has_no_share_and_the_timeline_carries_every_week():
    """Nothing settled is no share, not a zero one, and a week without a change still has its row.
    """
    per = {"a": [_change("2026-12-03T09:00:00+01:00", RECIPE, 4, 0, "measuring")]}
    weeks = [{"week": "2026-W49", "runs": 1}, {"week": "2026-W50", "runs": 0}]
    out = timeline.with_recipe_weeks(weeks, per)
    assert out[0]["recipe"] == {"changes": 1, "judgeable": 0, "pending": 1, "share": None}
    assert out[1]["recipe"]["changes"] == 0 and out[1]["runs"] == 0
