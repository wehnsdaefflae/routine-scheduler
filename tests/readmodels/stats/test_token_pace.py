"""How much this month has taken and where that rate lands by its end: a rate and a destination, with
no ceiling claimed."""

from datetime import UTC, datetime

from rsched.readmodels.stats.token_pace import MIN_ELAPSED_FRAC, fleet_pace, pace

#: Two months of spend, as `spend.monthly_spend` shapes it.
SERIES = {
    "months": ["2026-10", "2026-11"],
    "by_routine": {
        "alpha": {
            "2026-10": {"runs": 4, "tokens": 400_000, "volume": 900_000, "notional": 3.0},
            "2026-11": {"runs": 10, "tokens": 1_000_000, "volume": 4_000_000, "notional": 12.5},
        },
        "beta": {
            "2026-11": {"runs": 1, "tokens": 50_000, "volume": 60_000, "notional": 0.5},
        },
    },
}


#: Exactly half of November 2026 (30 days) elapsed.
HALFWAY = datetime(2026, 11, 16, 0, 0, tzinfo=UTC)


def test_the_projection_is_this_months_rate_carried_to_month_end():
    """Half the month gone and a million tokens spent projects two."""
    reading = pace(SERIES, "alpha", now=HALFWAY)
    assert reading["tokens"] == 1_000_000
    assert reading["elapsed_frac"] == 0.5
    assert reading["projected_tokens"] == 2_000_000
    assert reading["projected_volume"] == 8_000_000


def test_a_month_too_young_to_extrapolate_from_offers_no_projection():
    """One heavy run on the 2nd would project fifteen times itself. The count is still reported, and
    the forecast is None and not 0, which would read as heading for nothing."""
    reading = pace(SERIES, "alpha", now=datetime(2026, 11, 2, tzinfo=UTC))
    assert reading["elapsed_frac"] < MIN_ELAPSED_FRAC
    assert reading["projected_tokens"] is None
    assert reading["projected_volume"] is None
    assert reading["tokens"] == 1_000_000


def test_growth_is_measured_against_the_previous_month():
    """In volume, as the card's spend line does it; a routine with no month before this one is not
    growing."""
    reading = pace(SERIES, "alpha", now=HALFWAY)
    assert reading["growing"] is True
    assert reading["prev_tokens"] == 400_000
    beta = pace(SERIES, "beta", now=HALFWAY)
    assert beta["growing"] is False
    assert beta["prev_month"] is None
    assert beta["prev_tokens"] is None


def test_a_routine_the_series_never_saw_reads_nothing():
    """A row of zeros would claim it ran and spent nothing."""
    assert pace(SERIES, "never-ran", now=HALFWAY) is None
    assert pace({"months": [], "by_routine": {}}, "alpha", now=HALFWAY) is None


def test_a_month_that_names_none_is_read_as_over():
    """The series is parsed from a stream, so junk in it degrades."""
    broken = {"months": ["not-a-month"],
              "by_routine": {"alpha": {"not-a-month": {"tokens": 5, "volume": 5}}}}
    reading = pace(broken, "alpha", now=HALFWAY)
    assert reading["tokens"] == 5
    assert reading["elapsed_frac"] == 1.0
    assert reading["projected_tokens"] == 5


def test_the_fleet_reading_sums_every_routine():
    """A subscription's window is spent by all of them at once."""
    fleet = fleet_pace(SERIES, now=HALFWAY)
    assert fleet["tokens"] == 1_050_000
    assert fleet["volume"] == 4_060_000
    assert fleet["projected_tokens"] == 2_100_000
    assert fleet["projected_notional"] == 26.0
    assert fleet_pace({"months": [], "by_routine": {}}, now=HALFWAY) is None


def test_a_month_already_over_is_a_fact_not_a_forecast():
    """Its projection is its own figure."""
    reading = pace(SERIES, "alpha", now=datetime(2026, 12, 9, tzinfo=UTC))
    assert reading["elapsed_frac"] == 1.0
    assert reading["projected_tokens"] == reading["tokens"]
