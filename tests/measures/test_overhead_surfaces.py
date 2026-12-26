"""Where a routine over the process-overhead bar is told so: one health event a day, a row on the
setup surface with its remedy, a note from `rsched validate`, and the finish block of the next
run. One reading behind all four, so they cannot disagree."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from held_clock import NOW, hold_clock
from helpers import declare_outcome, health_events
from rsched.cli import validate
from rsched.core import ids, memo
from rsched.engine.prompt import finish_digest
from rsched.measures import overhead_alarm, overhead_reading
from rsched.setup.routine import overhead_nodes
from usage_rows import share_stream


def test_the_alarm_files_one_row_a_day_however_often_the_process_restarts(tmp_path, monkeypatch):
    """The latch is the health stream itself, so a new process remembers it; past the window the
    standing condition is filed again."""
    hold_clock(monkeypatch, overhead_alarm, ids)
    home = tmp_path / "routines"
    share_stream(home, [0.5, 0.6, 0.4])
    assert overhead_alarm.file_if_high(home, "r", "r:1") is True
    memo.reset()                       # a new process: nothing remembered but the stream itself
    assert overhead_alarm.file_if_high(home, "r", "r:2") is False
    [ev] = health_events(home, event="process_overhead_high")
    assert (ev["routine"], ev["median"], ev["threshold"]) == ("r", 0.5, overhead_reading.THRESHOLD)
    assert ev["runs"] == ["r:20261001-050000", "r:20261002-050000", "r:20261003-050000"]
    for hours, filed in ((overhead_alarm.LATCH_HOURS - 1, False),
                         (overhead_alarm.LATCH_HOURS + 1, True)):
        hold_clock(monkeypatch, overhead_alarm, ids, at=NOW + timedelta(hours=hours))
        assert overhead_alarm.file_if_high(home, "r", "r:3") is filed, hours


def test_the_alarm_is_silent_under_the_bar(tmp_path):
    """A median below the bar files nothing."""
    home = tmp_path / "routines"
    share_stream(home, [0.1, 0.1, 0.1])
    assert overhead_alarm.file_if_high(home, "r", "r:1") is False
    assert health_events(home, event="process_overhead_high") == []


def _cfg(tmp_path, *, enabled: bool = True):
    return SimpleNamespace(slug="r", dir=tmp_path / "routines" / "r", enabled=enabled)


def test_the_surface_row_names_the_figure_and_the_recipe_remedy(tmp_path):
    """The row carries the share a revision must bring down; a disabled routine has no runs to fix.
    """
    home = tmp_path / "routines"
    share_stream(home, [0.5, 0.6, 0.4])
    server = SimpleNamespace(routines_home=home)
    [node] = overhead_nodes(server, _cfg(tmp_path))
    assert (node["id"], node["severity"], node["source"]) == (
        "recipe:overhead", "note", {"recipe": "overhead"})
    assert node["fix"] == {"kind": "revise_recipe", "share": "50%"}
    assert "50%" in node["why"] and "27%" in node["why"]
    assert overhead_nodes(server, _cfg(tmp_path, enabled=False)) == []


def test_validate_prints_a_note_and_stays_green(cli_server, make_routine, capsys):
    """An advisory: the note names the remedy and the exit code stays zero."""
    d = make_routine(slug="testr")
    declare_outcome(d)
    share_stream(cli_server.routines_home, [0.5, 0.6, 0.4], slug="testr",
            recipe=overhead_reading.current_recipe(d))
    assert validate.cmd_validate(SimpleNamespace(routine="testr")) == 0
    out = capsys.readouterr().out
    assert "NOTE  recipe:overhead: its runs are dominated by its own process" in out
    assert "fix: revise its recipe so its runs stop spending 50%" in out


def test_the_finish_block_says_it_beside_the_recipe_ask(tmp_path):
    """The run that can revise the recipe reads the figure where the revision is asked for, and
    nowhere when it is not."""
    home = tmp_path / "routines"
    d = home / "r"
    d.mkdir(parents=True)
    share_stream(home, [0.5, 0.6, 0.4])
    block = finish_digest.digest_section(d)
    assert block.index("RECIPE REVISIONS:") < block.index("PROCESS OVERHEAD: for this routine,")
    assert "spent 50% of their actions" in block
    assert "PROCESS OVERHEAD" not in finish_digest.digest_section(d, recipe_ask=False)
    share_stream(home, [0.1, 0.1, 0.1, 0.1])          # a different size: the memo sees the change
    assert "PROCESS OVERHEAD" not in finish_digest.digest_section(d)
