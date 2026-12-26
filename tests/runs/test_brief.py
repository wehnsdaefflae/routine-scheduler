"""The operator's one line for a run started by hand, kept in the run's own directory."""

from __future__ import annotations

from rsched.runs import brief


def test_a_brief_round_trips_through_the_run_dir(tmp_path):
    brief.write(tmp_path, "  re-check\n the   figures  ")
    assert brief.read(tmp_path) == "re-check the figures"
    assert brief.read(tmp_path / "nowhere") == ""
