"""The `create_routine` DESIGN — what one call carries, under the keys the stored draft and a
queued proposal keep it by, and the confirm token a stored draft answers to.
"""

from __future__ import annotations

import dataclasses
import json

from create_routine_builders import ACTION, creation_ctx, creation_server
from rsched.engine.actions.create_routine import confirm as confirm_gate
from rsched.engine.actions.create_routine import draft, handler
from rsched.engine.actions.create_routine.draft import DRAFT_RELPATH, Design
from rsched.messages import pending

DESIGN_KEYS = ["slug", "name", "instruction", "workflow", "pattern", "setup", "done_when",
               "finish_line", "never", "produces", "carry_notes"]

STORED = {"slug": "arxiv-reading-list", "name": "Arxiv reading list",
          "instruction": "collect new AI papers and keep a list", "workflow": "general-task",
          "pattern": "", "setup": [], "done_when": ["the list is updated — daily"],
          "finish_line": [], "never": [], "produces": ["principal: Alex"],
          "pid": 4242, "user_replies": 3, "created_at": "2026-01-02T03:04:05+00:00"}


def test_a_design_reads_the_actions_generic_fields():
    """`target` names the new routine and `prompt` is its instruction; a list field keeps its
    non-empty strings, stripped, and a call naming no workflow is built on the default one."""
    design = Design.from_action({"target": " my-routine ", "name": "My routine",
                                 "prompt": " do it ", "setup": [" weekly ", "", 3, "inbox"],
                                 "never": "not a list"})
    assert (design.slug, design.name, design.instruction) == ("my-routine", "My routine", "do it")
    assert design.workflow == draft.DEFAULT_WORKFLOW
    assert design.setup == ["weekly", "inbox"]
    assert design.never == [] and design.produces == []


def test_the_stored_draft_keeps_the_design_under_its_own_field_names(tmp_path):
    """The draft file is the design plus which reply wrote it and when; a later leg compares a
    confirming call against those keys, so a renamed field would make every stored draft read
    as a design change and restart its round-trip."""
    ctx = creation_ctx(creation_server(tmp_path), home="conversations_home")
    handler.handle_create_routine(ctx, dict(ACTION))
    stored = json.loads((ctx.routine.dir / DRAFT_RELPATH).read_text(encoding="utf-8"))
    design = Design.from_action(ACTION)
    assert list(design.fields()) == DESIGN_KEYS
    assert set(stored) == {*DESIGN_KEYS, "pid", "user_replies", "created_at"}
    assert draft.holds(stored, design)
    assert not draft.holds(stored, dataclasses.replace(design, name="Another name"))


def test_a_queued_proposal_carries_the_design_verbatim(tmp_path):
    """A scheduled run's proposal stores the same mapping, so what the operator approves on the
    Decisions page is what the materializer builds from."""
    server = creation_server(tmp_path)
    handler.handle_create_routine(creation_ctx(server, home="routines_home"), dict(ACTION))
    [record] = pending.load_all(server.routines_home)
    assert record["fields"] == Design.from_action(ACTION).fields()


def test_a_stored_draft_answers_to_the_token_its_preview_handed_out():
    """The token is seeded on the draft's identity alone, as sorted JSON: a draft on disk keeps
    the token the user was shown whichever reply reads it back, and any design field or a new
    writing moment gives another."""
    assert confirm_gate.token_for(STORED) == "confirm-e809f0d59c"
    assert confirm_gate.token_for({**STORED, "pid": 1, "user_replies": 0}) == "confirm-e809f0d59c"
    assert confirm_gate.token_for({**STORED, "never": ["mail anyone"]}) != "confirm-e809f0d59c"
    assert confirm_gate.token_for({**STORED, "created_at": "2026-01-02T03:04:06+00:00"}) != (
        "confirm-e809f0d59c")
