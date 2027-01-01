"""The notes a conversation NAMES are copied into the routine it creates (D356): creation
transferred no knowledge at all, while the recipe it writes is free to open by telling the new
routine to read a note and to assert what is in it — false on the first run, at the cost of that
run. The drafting run names what to carry; nothing else travels.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from create_routine_builders import ACTION, approve_draft, creation_ctx, creation_server
from rsched.engine.actions.create_routine import carrynotes, draftlint, handler
from rsched.engine.actions.create_routine import confirm as confirm_gate
from rsched.engine.actions.create_routine.draft import DRAFT_RELPATH
from rsched.engine.memory import index as memory_index
from rsched.engine.observations.render import format_observation

NOTE = "ds4-steamlink-batocera-switching"
PROSE = f"Everything in `{NOTE}` is already paid for: READ IT IN FULL before anything is touched."


def _notebook(root: Path, *topics: str) -> Path:
    """A notebook as the engine writes one: a note per topic and the INDEX line owning each."""
    mem = root / carrynotes.MEM_DIRNAME
    mem.mkdir(parents=True, exist_ok=True)
    for topic in topics:
        (mem / f"{topic}.md").write_text(f"# {topic}\neleven root causes\n", encoding="utf-8")
        memory_index.upsert(mem, topic, f"what {topic} holds", {"stale_after": "2027-06-01"})
    return mem


def _age_draft(ctx, action=None):
    """The confirming call of a LATER leg: a pid of its own, plus the user's pick of the
    go-ahead option on the transcript. A confirm inside the drafting reply is held by design.
    """
    path = ctx.routine.dir / DRAFT_RELPATH
    draft = json.loads(path.read_text(encoding="utf-8"))
    draft["pid"] = os.getpid() + 1
    path.write_text(json.dumps(draft), encoding="utf-8")
    return approve_draft(ctx, {"confirm_token": confirm_gate.token_for(draft)}, action)


def _create(tmp_path, **fields):
    """Draft, approve and create — the round-trip a conversation makes. Returns `(obs, dir)`."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    _notebook(ctx.routine.dir, NOTE)
    action = {**ACTION, "prompt": f"collect papers. {PROSE}", **fields}
    draft = handler.handle_create_routine(ctx, action)
    assert draft.get("draft"), draft
    obs = handler.handle_create_routine(ctx, _age_draft(ctx, action))
    assert obs.get("created"), obs
    return obs, server.routines_home / ACTION["target"]


def test_a_named_note_arrives_in_the_new_routines_notebook(tmp_path):
    """The whole point: the routine can open the note its own recipe told it to read."""
    obs, routine_dir = _create(tmp_path, carry_notes=[NOTE])
    note = routine_dir / carrynotes.MEM_DIRNAME / f"{NOTE}.md"
    assert note.is_file(), "the note the brief names did not arrive"
    assert "eleven root causes" in note.read_text(encoding="utf-8")
    assert obs["memory_notes_carried"] == [NOTE]


def test_the_carried_note_brings_its_own_index_line(tmp_path):
    """A note without its line is a file the digest never mentions: the subject and the staleness
    date the creating run wrote are what make it findable."""
    _, routine_dir = _create(tmp_path, carry_notes=[NOTE])
    index = (routine_dir / carrynotes.MEM_DIRNAME / memory_index.FILE).read_text(encoding="utf-8")
    assert index.startswith(f"- {NOTE}.md: what {NOTE} holds")
    assert "stale after 2027-06-01" in index
    assert memory_index.topics(routine_dir / carrynotes.MEM_DIRNAME) == [NOTE]


def test_nothing_else_of_the_notebook_travels(tmp_path):
    """Copying a whole notebook hands a new routine a store of someone else's context."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    _notebook(ctx.routine.dir, NOTE, "unrelated-private-topic")
    action = {**ACTION, "prompt": f"collect papers. {PROSE}", "carry_notes": [NOTE]}
    handler.handle_create_routine(ctx, action)
    handler.handle_create_routine(ctx, _age_draft(ctx, action))
    carried = server.routines_home / ACTION["target"] / carrynotes.MEM_DIRNAME
    assert memory_index.topics(carried) == [NOTE]


def test_a_routine_created_without_naming_notes_gets_none(tmp_path):
    """Unchanged behaviour where nothing is asked for: no notebook, and no key claiming one."""
    obs, routine_dir = _create(tmp_path)
    assert not (routine_dir / carrynotes.MEM_DIRNAME).exists()
    assert "memory_notes_carried" not in obs


def test_the_warning_goes_silent_for_a_note_that_is_carried(tmp_path):
    """F1118's warning says the knowledge will NOT arrive. Once a draft can carry notes it must
    fire only on the notes not carried, or it warns about every note brought along correctly and
    teaches its reader to skip the sentence."""
    mem = _notebook(tmp_path, NOTE)
    warned = draftlint.preview_keys({"instruction": PROSE}, mem)
    assert [f["note"] for f in warned["memory_notes"]] == [NOTE]
    carried = draftlint.preview_keys({"instruction": PROSE, "carry_notes": [NOTE]}, mem)
    assert "memory_notes" not in carried and "memory_warning" not in carried
    assert carried["memory_notes_carried"] == [NOTE]


def test_a_note_named_to_carry_that_the_creator_does_not_hold_is_said_at_draft_time(tmp_path):
    """A typo in the topic would otherwise be discovered by the new routine, on its first run,
    reading a recipe that asserts the note is there."""
    keys = draftlint.preview_keys({"instruction": PROSE, "carry_notes": ["no-such-note"]},
                                  _notebook(tmp_path, NOTE))
    assert keys["memory_notes_absent"] == ["no-such-note"]
    assert "no-such-note" in keys["memory_carry_warning"]
    assert "Nothing is blocked" in keys["memory_carry_warning"]


def test_the_model_reads_what_was_carried_and_what_was_not(tmp_path):
    """Computed is not shown: a key that rides the observation dict alone reaches nobody, which
    is how the reserved-path warning warned no one for two releases."""
    server = creation_server(tmp_path)
    ctx = creation_ctx(server, home="conversations_home")
    _notebook(ctx.routine.dir, NOTE)
    action = {**ACTION, "prompt": f"collect papers. {PROSE}",
              "carry_notes": [NOTE, "no-such-note"]}
    draft = handler.handle_create_routine(ctx, action)
    assert draft["memory_carry_warning"] in format_observation(draft)
    obs = handler.handle_create_routine(ctx, _age_draft(ctx, action))
    text = format_observation(obs)
    assert NOTE in text and "no-such-note" in text
    assert obs["memory_notes_missing"] == ["no-such-note"]


def test_a_missing_note_never_costs_the_routine_its_creation(tmp_path):
    """The user approved a routine, not a notebook: a note that cannot be read is reported, and
    the routine is still built."""
    obs, routine_dir = _create(tmp_path, carry_notes=["no-such-note"])
    assert obs["created"] and routine_dir.is_dir()
    assert obs["memory_notes_carried"] == [] and obs["memory_notes_missing"] == ["no-such-note"]


def test_a_topic_is_taken_however_the_drafting_run_writes_it():
    """The digest prints a note as a FILENAME, so a run naming it that way means the note."""
    assert carrynotes.requested([f"{NOTE}.md", f" {NOTE} ", NOTE]) == [NOTE]
    assert carrynotes.requested(["INDEX.md", "", None]) == []
    assert carrynotes.requested("not-a-list") == []
