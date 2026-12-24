"""A reminder pattern that backtracks catastrophically is cut off at `MATCH_TIMEOUT_S` and reads
as not firing, so it cannot stall the hold check every action passes (D257,
rsched/reminders/remind_match.py); the write gate compiles on the same engine the match runs on."""

from __future__ import annotations

import time

from helpers import reminder
from rsched.reminders import remind_match
from rsched.reminders import reminder_checks as checks


def test_a_catastrophic_pattern_is_cut_off_and_does_not_fire():
    slow = reminder(regex=r"^(a+)+$")
    started = time.monotonic()
    assert slow.matches("a" * 40 + "!") is False
    assert time.monotonic() - started < remind_match.MATCH_TIMEOUT_S * 40


def test_an_ordinary_pattern_still_fires_within_the_limit():
    assert reminder(regex=r"^util:danger").matches("util:danger rm -rf x") is True


def test_the_write_gate_refuses_what_the_match_engine_cannot_compile():
    assert "not a valid regular expression" in str(checks.regex_problem("^util:(", kind="action"))
