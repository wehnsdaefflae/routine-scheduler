"""The setup surfaces tell a conversation by the ONE definition, and agree on the error path:
F1062's copy of `paths.directly_under` answered the OPPOSITE on an unresolvable path, so the
routine was taken for a conversation and its rows skipped, and it let a symlink loop's
RuntimeError escape.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from rsched.paths import directly_under
from rsched.readmodels import surface_gate, surface_outcome, surface_overhead


def test_a_dir_directly_under_the_conversations_home_is_one(tmp_path: Path) -> None:
    conversations = tmp_path / "conversations"
    (conversations / "chat-1").mkdir(parents=True)
    server = SimpleNamespace(conversations_home=conversations)

    assert surface_outcome.is_conversation(server, conversations / "chat-1") is True
    assert surface_outcome.is_conversation(server, tmp_path / "routines" / "nightly") is False


def test_a_path_that_cannot_be_resolved_is_under_nothing(tmp_path: Path) -> None:
    """The divergence itself: a symlink loop raises RuntimeError, not OSError, and the answer
    for an unresolvable path is False — a routine whose dir cannot be resolved is NOT silently
    reclassified as a conversation and skipped."""
    conversations = tmp_path / "conversations"
    conversations.mkdir()
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    server = SimpleNamespace(conversations_home=conversations)

    assert surface_outcome.is_conversation(server, loop / "routine") is False


def test_a_server_with_no_conversations_home_has_no_conversations(tmp_path: Path) -> None:
    assert surface_outcome.is_conversation(SimpleNamespace(), tmp_path) is False
    assert surface_outcome.is_conversation(
        SimpleNamespace(conversations_home=None), tmp_path) is False


def test_every_surface_asks_the_same_predicate_and_it_is_the_canonical_one() -> None:
    """One definition: the three surfaces hold the same object, and it delegates to
    `paths.directly_under` rather than re-implementing the comparison."""
    assert surface_gate.is_conversation is surface_outcome.is_conversation
    assert surface_overhead.is_conversation is surface_outcome.is_conversation
    assert surface_outcome.directly_under is directly_under
