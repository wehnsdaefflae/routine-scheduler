"""A routine draft that cites the CREATOR's memory notes says so before the routine exists:
creation copies no note, so a recipe asserting that what is in one is already paid for is false
on that routine's first run, and the facts are re-earned at the cost of it (`ds4-switch-doctor`,
2026-12-30).
"""

from __future__ import annotations

from pathlib import Path

from create_routine_builders import ACTION, creation_ctx, creation_server
from rsched.engine.actions.create_routine import draftlint, handler
from rsched.engine.observations.render import format_observation

#: The specimen's own shape: a recipe opening on two backticked slug-named notes it says are
#: already paid for.
DS4_PROSE = ("Two memory notes carry what earlier runs paid for: `ds4-steamlink-batocera-"
             "switching` (how the rig is wired) and `t630-batocera-setup` (the box itself). "
             "READ EACH IN FULL FIRST, before anything is touched.")


def _notebook(root: Path, *topics: str) -> Path:
    """A notebook on disk the way a real one looks — a note per topic, plus the INDEX line the
    engine owns. Returns the `.memory` dir.
    """
    mem = root / draftlint.MEM_DIRNAME
    mem.mkdir(parents=True, exist_ok=True)
    for topic in topics:
        (mem / f"{topic}.md").write_text(f"# {topic}\nwhat a run paid for\n", encoding="utf-8")
    (mem / "INDEX.md").write_text(
        "".join(f"- {t}.md: what {t} holds\n" for t in topics), encoding="utf-8")
    return mem


def test_a_draft_citing_the_creators_notes_is_warned_about(tmp_path):
    """The live shape, measured on the specimen's own prose: both notes are named, with how
    often each is cited.
    """
    mem = _notebook(tmp_path, "ds4-steamlink-batocera-switching", "t630-batocera-setup")
    keys = draftlint.preview_keys({"instruction": DS4_PROSE}, mem)
    assert [f["note"] for f in keys["memory_notes"]] == [
        "ds4-steamlink-batocera-switching", "t630-batocera-setup"]
    assert all(f["mentions"] == 1 for f in keys["memory_notes"])


def test_the_warning_says_whose_the_notes_are_and_that_nothing_is_blocked(tmp_path):
    """A warning read as a veto sends the run looking for an override; one that does not say
    what to do instead costs the reader the same run it exists to save.
    """
    keys = draftlint.preview_keys({"instruction": DS4_PROSE},
                                  _notebook(tmp_path, "t630-batocera-setup"))
    warning = keys["memory_warning"]
    assert "t630-batocera-setup" in warning
    assert "Nothing is blocked here" in warning
    assert "FIRST" in warning, "the run the cost lands on"
    assert "INTO the instruction" in warning, "where the facts have to go instead"


def test_every_field_that_carries_prose_is_scanned(tmp_path):
    """A note promised in `done_when` is exactly as false as one promised in the instruction."""
    mem = _notebook(tmp_path, "probe-traps")
    for field in ("instruction", "done_when", "never", "setup", "finish_line"):
        value = "apply what `probe-traps` already holds"
        draft = {field: value if field == "instruction" else [value]}
        assert draftlint.preview_keys(draft, mem).get("memory_notes"), f"{field} not scanned"


def test_a_one_word_topic_is_matched_only_where_it_is_marked_as_a_name(tmp_path):
    """`people`, `sources`, `browser` are real topic names on this instance AND ordinary English
    words. Warning on the word would fire on nearly every draft, and a lint that cries wolf is
    skipped whole — so a bare word is not a citation and a marked one is.
    """
    mem = _notebook(tmp_path, "sources")
    assert draftlint.preview_keys(
        {"instruction": "read the sources each morning and list what changed"}, mem) == {}
    for marked in ("read `sources` first", 'read "sources" first', "read sources.md first"):
        assert draftlint.preview_keys({"instruction": marked}, mem).get("memory_notes"), marked


def test_a_note_nobody_holds_and_a_creator_with_no_notebook_add_nothing(tmp_path):
    """The common case contributes no key at all: a drafting run with an empty notebook has
    nothing to promise, and a name no note carries is just a word.
    """
    assert draftlint.preview_keys({"instruction": DS4_PROSE}, None) == {}
    assert draftlint.preview_keys({"instruction": DS4_PROSE}, tmp_path / "nothing-here") == {}
    assert draftlint.preview_keys({"instruction": DS4_PROSE},
                                  _notebook(tmp_path, "unrelated-topic")) == {}
    assert draftlint.memory_findings(None, "anything") == []
    assert draftlint.memory_warning([]) == ""


def test_the_notebook_read_is_the_creating_runs_own(tmp_path):
    """End to end through the handler: the notes come from the run making the draft, which is
    the only notebook that exists yet — the new routine has none until it is created.
    """
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    _notebook(ctx.routine.dir, "t630-batocera-setup")
    obs = handler.handle_create_routine(
        ctx, {**ACTION, "prompt": f"collect papers. {DS4_PROSE}"})
    assert obs.get("draft")                                   # warned, never refused
    assert [f["note"] for f in obs["memory_notes"]] == ["t630-batocera-setup"]
    assert not (server.routines_home / ACTION["target"]).exists()


def test_the_model_reads_the_lint_it_is_warned_by(tmp_path):
    """The warnings rode the observation dict only, and `_choice_lists` rendered the catalog,
    the settings patterns and the design checks — so neither lint sentence reached the model
    that writes the recipe, and a draft could be warned about with nobody warned. Both must be
    in the TEXT.
    """
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    _notebook(ctx.routine.dir, "t630-batocera-setup")
    obs = handler.handle_create_routine(
        ctx, {**ACTION, "prompt": f"keep state/obligations.json fresh. {DS4_PROSE}"})
    text = format_observation(obs)
    assert obs["memory_warning"] in text
    assert obs["reserved_warning"] in text
