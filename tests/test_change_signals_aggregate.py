"""`aggregate` reads a signal with `fmean`, which is only safe while the difference from
`statistics.mean` stays far below every threshold `compare` decides a verdict with.
"""

from __future__ import annotations

from collections.abc import Iterator
from statistics import mean

from rsched.readmodels import change_signals as cs


def _numbers(seed: int) -> Iterator[float]:
    """A deterministic stream in [0, 1) — a fixed generator, not `random`, so the drift these
    tests measure is the same number on every machine and in every re-run.
    """
    state = seed
    while True:
        state = (state * 6364136223846793005 + 1442695040888963407) % (1 << 64)
        yield (state >> 11) / float(1 << 53)


def _samples(seed: int, count: int) -> list[list[float]]:
    nums = _numbers(seed)
    scales = (1.0, 100.0, 1e6)
    out = []
    for i in range(count):
        size = 1 + int(next(nums) * 60)
        scale = scales[i % len(scales)]
        out.append([next(nums) * scale for _ in range(size)])
    return out


def _runs(values: list[float | None], name: str) -> list[dict]:
    return [{name: v} for v in values]


def _mean_signal() -> cs.Signal:
    return next(s for s in cs.SIGNALS if s.how == "mean")


def _median_signal() -> cs.Signal:
    return next(s for s in cs.SIGNALS if s.how == "median")


def test_a_mean_signal_reads_what_statistics_mean_reads_to_within_a_float_ulp():
    sig = _mean_signal()
    worst = 0.0
    for values in _samples(11, 400):
        exact = mean(values)
        got = cs.aggregate(_runs(values, sig.name), sig)
        assert got is not None
        worst = max(worst, abs(got - exact) / abs(exact))
    assert worst < 1e-12, f"fmean drifted {worst:.2e} from mean — too far to be float noise"


def test_no_mean_signal_decides_within_float_noise_of_its_own_threshold():
    """The whole safety argument: a threshold anywhere near float precision would make the
    difference between the two means decide a verdict, so a new signal must not introduce one.
    """
    for sig in cs.SIGNALS:
        bar = sig.threshold if sig.how == "mean" else sig.floor or sig.threshold
        assert bar > 1e-6, f"{sig.name}'s bar {bar} is close enough to float noise to turn on it"


def test_both_means_reach_the_same_verdict_on_every_mean_signal():
    pairs = _samples(23, 120)
    for sig in cs.SIGNALS:
        if sig.how != "mean":
            continue
        for i in range(0, len(pairs) - 1, 2):
            before, after = pairs[i], pairs[i + 1]
            fast = cs.compare(cs.aggregate(_runs(before, sig.name), sig),
                              cs.aggregate(_runs(after, sig.name), sig), sig)
            exact = cs.compare(mean(before), mean(after), sig)
            assert fast == exact, f"{sig.name}: {fast} != {exact}"


def test_a_heavy_tailed_signal_still_reads_its_median():
    """volume, turns and elapsed_s are median signals BECAUSE they are heavy-tailed — a mean of
    any kind would let one outlying run move the reading.
    """
    sig = _median_signal()
    values = [1.0, 1.0, 1.0, 1.0, 1000.0]
    assert cs.aggregate(_runs(values, sig.name), sig) == 1.0


def test_a_signal_no_run_carries_reads_none_rather_than_zero():
    sig = _mean_signal()
    assert cs.aggregate(_runs([None, None], sig.name), sig) is None
    assert cs.aggregate([], sig) is None


def test_runs_without_the_reading_are_skipped_not_counted_as_zero():
    sig = _mean_signal()
    got = cs.aggregate(_runs([2.0, None, 4.0], sig.name), sig)
    assert got == 3.0
