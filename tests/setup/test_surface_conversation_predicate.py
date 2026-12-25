"""The setup surface's rows tell a conversation by the ONE definition, and agree on the error
path: a copy of `paths.directly_under` answered the OPPOSITE on an unresolvable path, so the
routine was taken for a conversation and its rows skipped, and it let a symlink loop's
RuntimeError escape.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace

from rsched.core.paths import directly_under
from rsched.setup import routine


def test_a_dir_directly_under_the_conversations_home_is_one(tmp_path: Path) -> None:
    conversations = tmp_path / "conversations"
    (conversations / "chat-1").mkdir(parents=True)
    server = SimpleNamespace(conversations_home=conversations)

    assert routine.is_conversation(server, conversations / "chat-1") is True
    assert routine.is_conversation(server, tmp_path / "routines" / "nightly") is False


def test_a_path_that_cannot_be_resolved_is_under_nothing(tmp_path: Path) -> None:
    """The divergence itself: a symlink loop raises RuntimeError, not OSError, and the answer
    for an unresolvable path is False — a routine whose dir cannot be resolved is NOT silently
    reclassified as a conversation and skipped."""
    conversations = tmp_path / "conversations"
    conversations.mkdir()
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    server = SimpleNamespace(conversations_home=conversations)

    assert routine.is_conversation(server, loop / "routine") is False


def test_a_server_with_no_conversations_home_has_no_conversations(tmp_path: Path) -> None:
    assert routine.is_conversation(SimpleNamespace(), tmp_path) is False
    assert routine.is_conversation(
        SimpleNamespace(conversations_home=None), tmp_path) is False


def test_every_row_asks_the_same_predicate_and_it_is_the_canonical_one() -> None:
    """One definition: no row of the routine's own compares a dir against the conversations
    home itself — `is_conversation` is the only reader of it, and it delegates to
    `paths.directly_under` rather than re-implementing the comparison."""
    assert routine.directly_under is directly_under
    readers = [fn.name for fn in ast.walk(ast.parse(inspect.getsource(routine)))
               if isinstance(fn, ast.FunctionDef) and "conversations_home" in ast.unparse(fn)]
    assert readers == ["is_conversation"]


def test_the_phase_row_survives_a_routine_dir_that_cannot_be_resolved(tmp_path: Path) -> None:
    """The phase row kept its own copy of the comparison, which caught OSError only: a routine
    dir inside a symlink loop raised RuntimeError out of the whole surface. It asks the one
    predicate now, so the dir is under nothing and the row simply has nothing to say."""
    conversations = tmp_path / "conversations"
    conversations.mkdir()
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    server = SimpleNamespace(conversations_home=conversations, routines_home=tmp_path)
    cfg = SimpleNamespace(slug="r", dir=loop / "routine", enabled=True)

    assert routine.phase_nodes(server, cfg) == []
