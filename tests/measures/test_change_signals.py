"""The signals a change is judged on: how each is read from a run's record, folded over a side and
compared. What a run's record does not carry, or counted by another ruler, is no reading and never
a zero, and an effect is one only past the signal's own threshold and floor."""

from __future__ import annotations

from statistics import mean

import pytest

from helpers import measured_run
from rsched.measures.changes import signals


def test_a_signal_needs_both_its_threshold_and_its_floor_to_move():
    """Three times a small volume is still small; a reading missing on one side compares as nothing.
    """
    volume = signals.BY_NAME["volume"]
    assert signals.compare(100_000, 300_000, volume) == 0       # 3x, but under the floor
    assert signals.compare(4_000_000, 9_000_000, volume) == -1
    assert signals.compare(9_000_000, 4_000_000, volume) == 1
    met = signals.BY_NAME["met_rate"]
    assert signals.compare(0.9, 0.6, met) == -1 and signals.compare(None, 1, met) == 0


def _fold(name: str, values: list[float | None]) -> float | None:
    return signals.aggregate([{name: v} for v in values], signals.BY_NAME[name])


def test_a_run_without_the_reading_is_left_out_and_a_side_without_one_reads_none():
    """Counted as zero, a run nobody measured would be the best run on its side."""
    assert _fold("holds", [2.0, None, 4.0]) == 3.0
    assert _fold("holds", [None, None]) is None
    assert _fold("holds", []) is None


@pytest.mark.parametrize("name", ["volume", "turns", "elapsed_s"])
def test_a_heavy_tailed_signal_reads_its_median(name):
    """One outlying run must not move the reading of a cost."""
    assert _fold(name, [1.0, 1.0, 1.0, 1.0, 1000.0]) == 1.0


def test_a_mean_reads_true_at_every_scale_a_signal_has():
    """The fold is the fast float mean: it must agree with the exact one far below the smallest
    difference any signal calls an effect."""
    smallest = min(s.threshold for s in signals.SIGNALS if s.how == "mean")
    assert smallest > 1e-6
    for scale in (1e-3, 1.0, 1e6):
        values = [scale * (7 * i % 11) / 11 for i in range(1, 61)]
        assert _fold("holds", values) == pytest.approx(mean(values), rel=1e-12)


@pytest.mark.parametrize(("name", "before", "since"), [
    ("challenged", "0.370.2", "0.371.1"),
    ("stages_skipped", "0.366.9", "0.366.10"),
])
def test_a_count_is_compared_only_where_it_was_counted_the_same_way(name, before, since):
    """A release that changed what a signal counts moved the ruler, not the routine: a run before
    that signal's own cutoff has no reading for it, and its other signals are untouched."""
    old, new = measured_run(1, engine=before), measured_run(2, engine=since)
    old["quality"][name] = new["quality"][name] = 2
    assert signals.run_signals(old)[name] is None
    assert signals.run_signals(new)[name] == 2
    assert signals.run_signals(old)["interventions"] == 0
