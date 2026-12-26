"""Wrong turns folded by cause: one mistake is one row, whatever routine made it and wherever the
recorder cut its message, and two mistakes never share one."""

from __future__ import annotations

import pytest

from health_rows import write_health
from held_clock import ago, hold_clock
from helpers import tmp_server
from rsched.engine.loop.wrongturn import EVENT
from rsched.health import stream
from rsched.readmodels.health import wrong_turns
from rsched.readmodels.health.wrong_turns import cause, fold


@pytest.mark.parametrize(("left", "right"), [
    ("accounting: '[\"d2 met: every part of the subject was read live this run",
     "accounting: '[\"d2 met: a different run's own accounting, cut at another point"),
    ("kind: 'code-search' is not one of ['util', 'write_util', 'remove_util', 'read_file",
     "kind: 'websearch' is not one of ['util', 'write_util', 'remove_util', 'read_fi"),
    ("paths: ['STATE.md', 'WORKLOG.md', 'state/obligations.json', 'stages/orient",
     "paths: ['/srv/tagfs/state/units.json', '/srv/tagfs/state/feed-status.json"),
    ("no such file: 'state/worklog", "no such file: 'stages/orient.m"),
])
def test_a_detail_cut_mid_value_folds_with_the_same_mistake_cut_elsewhere(left, right):
    """The recorder keeps the head of a message, so a value may arrive without its closing quote or
    bracket; masked only when closed, each occurrence would be a row of its own."""
    assert cause(f"turn 12: {left}") == cause(f"turn 300: {right}")


def test_a_complete_detail_keeps_everything_but_what_varies():
    """The turn, the values and the numbers go; a bracket that closes is never taken for a cut one,
    however long the detail."""
    assert cause("turn 3: max_lines: 2500 is greater than the maximum of 500") == (
        "max_lines: N is greater than the maximum of N")
    assert cause("turn 59: kind=ask_user: ['options'] belong to EACH question when you pass "
                 "'questions'") == (
        "kind=ask_user: ['…'] belong to EACH question when you pass '…'")
    assert cause("turn 50: remind_feedback: [{'id': 'rem-1', 'label': 'would_have'}, "
                 "{'id': 'rem-2', 'label': 'didnt'}] is not of type 'object'") == (
        "remind_feedback: {…} is not of type '…'")
    assert cause("turn 7: paths: ['a', 'b'] has too many items") == (
        "paths: ['…', '…'] has too many items")


def test_two_different_mistakes_do_not_fold_into_one():
    """Masking a cut value must not swallow the text that tells two messages apart."""
    assert cause("turn 1: accounting: 'b1 met: something") != cause(
        "turn 1: paths: ['one.md', 'two.md")
    assert cause("turn 1: kind=report: 'closes' is valid only together with 'answers'") != (
        cause("turn 1: kind=report: 'supersedes' needs 'target'"))


def test_the_most_frequent_cause_leads_with_who_made_it_and_its_newest_words(tmp_path, monkeypatch):
    """Turns count and routines are named beside them; what the bound leaves out is counted too."""
    hold_clock(monkeypatch, stream)
    monkeypatch.setattr(wrong_turns, "MAX_ROWS", 1)
    server = tmp_server(tmp_path)
    write_health(server.routines_home, [
        {"event": EVENT, "routine": slug, "run_id": f"{slug}:r", "ts": ago(hours),
         "reason": "schema", "model": "m", "detail": detail} for slug, hours, detail in [
             ("alpha", 1, "turn 9: max_lines: 900 is greater than the maximum of 500"),
             ("beta", 5, "turn 3: max_lines: 2500 is greater than the maximum of 500"),
             ("beta", 2, "turn 4: kind=report: 'supersedes' needs 'target'")]])
    out = fold(server)
    assert (out["total"], out["causes"]) == (3, 2)
    [row] = out["rows"]
    assert (row["count"], row["routines"], row["models"]) == (2, {"alpha": 1, "beta": 1}, {"m": 2})
    assert "900" in row["detail"] and row["last_ts"] == ago(1)
