"""Every finishing routine run OWES a recipe verdict, and a verdict of "no change" files no card. The ask used to close by telling a complying run to write no line at all, which made an answered ask and an unaddressed one byte-identical in the record — the very thing `recipeproposal.null_verdict` exists to tell apart.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from rsched.engine.finish import recipeproposal, rungs

MARKER = recipeproposal.MARKER


def test_both_ask_wordings_require_a_line_even_when_nothing_changes():
    """A run whose recipe held must still SAY so on a marked line. Without that the record
    cannot distinguish a recipe nobody judged from one judged fine, run after run.
    """
    for unlocked in (True, False):
        ask = recipeproposal.digest_ask(unlocked=unlocked)
        assert "needs no line" not in ask, (
            f"the {'unlocked' if unlocked else 'locked'} ask still excuses silence")
        assert MARKER in ask, "the ask must name the marker a verdict is written on"
        assert "even when" in ask or "every" in ask, (
            "the ask must say the verdict is owed whether or not the recipe changes")


@pytest.mark.parametrize("line", [
    "none — the recipe served this run as written.",
    "no change needed in main.md/stages/.",
])
def test_a_no_change_verdict_still_files_no_proposal(line):
    """His second clause: no proposal when the recipe needs no revision. The verdict is now
    OWED, so the null path carries more traffic than before and must stay silent on cards.
    """
    assert recipeproposal.extract(f"Done.\n{MARKER} {line}") == []
    assert recipeproposal.null_verdict(f"Done.\n{MARKER} {line}") is True


def test_the_rung_is_declared_and_asked_in_check_finish(tmp_path):
    """A guard the ladder does not declare is a guard the console cannot name."""
    assert "recipe_verdict" in rungs.RUNG_BY_KEY
    rung = rungs.RUNG_BY_KEY["recipe_verdict"]
    assert rung.on_revise_leg is False, "the proposing leg already answered the ask"
    assert rung in rungs.RUNGS, "declared but never asked in the ladder"
    # one deferral per guard scope, so it can never trap a run
    finish = rungs.Finish(SimpleNamespace(), _ctx(tmp_path),
                         {"kind": "finish", "summary": "**Work:** shipped two fixes."})
    message, keys = rung.ask(finish)
    assert keys == {"recipe_verdict": True} and MARKER in message
    assert rung.ask(finish) is None, "asked twice in one guard scope"


def _ctx(tmp_path: Path, *, unlocked: bool = False):
    events: list[tuple[str, dict]] = []
    return SimpleNamespace(
        depth=0, run_id="a-routine:1", turn=3, filed=events, goals=[],
        routine=SimpleNamespace(dir=tmp_path, slug="a-routine", name="A routine", tags=[]),
        grants=SimpleNamespace(recipe_unlocked=unlocked),
        server=SimpleNamespace(conversations_home=tmp_path / "conversations",
                               background_home=tmp_path / "background"),
        transcript=SimpleNamespace(event=lambda t, p, **kw: events.append((t, p))),
        write_status=lambda *a, **k: None)


@pytest.mark.parametrize(("summary", "answered"), [
    ("**Work:** shipped two fixes.", False),
    (f"**Work:** shipped two fixes.\n{MARKER} none — the recipe served this run as written.",
     True),
    (f"**Work:** shipped two fixes.\n{MARKER} main.md — name the ledger before the sweep.",
     True),
])
def test_the_guard_reads_the_summary_for_a_verdict(tmp_path, summary, answered):
    """The predicate behind the rung: a summary carrying EITHER a real revision or a null
    verdict has answered; one carrying neither has not.
    """
    assert recipeproposal.answered_the_ask(summary) is answered


def test_only_a_run_with_a_recipe_of_its_own_is_asked_for_a_verdict(tmp_path, monkeypatch):
    """The rung reads the SAME predicate as the ask: a conversation has no recipe of its own
    and a child's task is its parent's brief, so neither may be held for a verdict ("never
    suggest recipe improvements for anything else but routine runs", operator 2026-10-30).
    """
    assert "recipeproposal.asks_for_revisions" in inspect.getsource(rungs._recipe_verdict), (
        "the guard must ask the ask's own predicate, or it holds conversations too")
    silent = {"kind": "finish", "summary": "**Work:** shipped two fixes."}
    monkeypatch.setattr(recipeproposal, "asks_for_revisions", lambda _ctx: False)
    assert rungs._recipe_verdict(rungs.Finish(SimpleNamespace(), _ctx(tmp_path), silent)) is None


def test_a_loop_without_the_once_field_is_not_an_exception_on_the_finish_path(tmp_path):
    """A guard that RAISES costs the run its finish — worse than one that never fires. The
    once-field is read with an explicit default, like every other access policy on the ladder.
    """
    loop = SimpleNamespace()        # a hand-built loop that never ran `configure`
    finish = rungs.Finish(loop, _ctx(tmp_path), {"kind": "finish", "summary": "no verdict"})
    assert rungs._recipe_verdict(finish) is not None
    assert loop._recipe_asked is True


def test_a_bare_marker_with_nothing_after_it_answers_nothing():
    """The same strictness both existing readers use, so prose is never read as a verdict."""
    assert recipeproposal.answered_the_ask(f"Work done.\n{MARKER}") is False
    assert recipeproposal.answered_the_ask("I thought about RECIPE REVISION a lot.") is False
