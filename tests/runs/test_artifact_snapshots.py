"""Rewinding a conversation puts its FILES back too: a bounded store of what `artifacts/` held after
each reply that wrote some, and the restore a rewind makes from it."""

from __future__ import annotations

from pathlib import Path

import pytest

from conversation_events import obs, turn, write_events
from rsched.runs import artifact_snapshots
from rsched.runs.artifact_snapshots import KEEP, SNAP_DIR
from rsched.runs.rewind import rewind_transcript

TS = "20261110-140003"


@pytest.fixture
def conversation(tmp_path):
    d = tmp_path / "c-x"
    (d / "artifacts").mkdir(parents=True)
    return d


def _reply(conversation: Path, turn_no: int, text: str) -> Path | None:
    """A reply that ended on `turn_no` having written report.md, and the snapshot it left."""
    (conversation / "artifacts" / "report.md").write_text(text, encoding="utf-8")
    return artifact_snapshots.take(conversation, TS, turn_no)


def _report(conversation: Path) -> str:
    return (conversation / "artifacts" / "report.md").read_text(encoding="utf-8")


def test_a_reply_that_wrote_files_leaves_a_snapshot_named_for_its_turn(conversation):
    """In a dotted folder, so the console never lists a snapshot as a deliverable."""
    snap = _reply(conversation, 3, "first draft")
    assert snap.name == f"{TS}-t3" and snap.parent.name.startswith(".")
    assert (snap / "report.md").read_text(encoding="utf-8") == "first draft"


def test_a_reply_that_wrote_nothing_costs_no_snapshot(conversation):
    """The common case: an empty copy per reply would push the real ones out of the bound."""
    assert artifact_snapshots.take(conversation, TS, 1) is None
    assert not (conversation / SNAP_DIR).exists()


def test_the_store_keeps_the_newest_turns_and_a_turn_is_a_number(conversation):
    """Unbounded, a long conversation with large files grows without anyone noticing. As text,
    `-t10` sorts before `-t9`: the store would prune the newest and restore turn 9 for turn 10."""
    last = KEEP + 3
    for n in range(1, last + 1):
        _reply(conversation, n, f"turn {n}")
    kept = {p.name for p in (conversation / SNAP_DIR).iterdir() if p.is_dir()}
    assert kept == {f"{TS}-t{n}" for n in range(4, last + 1)}
    assert artifact_snapshots.restore(conversation, 10)["from"] == f"{TS}-t10"
    assert _report(conversation) == "turn 10"


@pytest.mark.parametrize(("kept_through", "restored"), [(3, 3), (5, 3), (7, 7), (0, None)])
def test_a_restore_takes_the_newest_snapshot_at_or_before_the_turn(
        conversation, kept_through, restored):
    """Nothing at or before it is None and never a success: the conversation may have written no
    file by then, or its history was pruned."""
    for n in (1, 3, 7):
        _reply(conversation, n, f"at turn {n}")
    (conversation / "artifacts" / "report.md").write_text("live", encoding="utf-8")
    out = artifact_snapshots.restore(conversation, kept_through)
    assert (out and out["from"]) == (restored and f"{TS}-t{restored}")
    assert _report(conversation) == (f"at turn {restored}" if restored else "live")


def test_a_restore_replaces_the_folder_and_keeps_aside_what_was_live(conversation):
    """A file only the discarded reply wrote is exactly what someone would act on, so it does not
    stay. A rewind can be regretted too, so nothing live is destroyed."""
    _reply(conversation, 1, "at turn 1")
    (conversation / "artifacts" / "report.md").write_text("being discarded", encoding="utf-8")
    (conversation / "artifacts" / "extra.md").write_text("a discarded reply's", encoding="utf-8")
    out = artifact_snapshots.restore(conversation, 1)
    assert [p.name for p in (conversation / "artifacts").iterdir()] == ["report.md"]
    assert out["kept"] == f"pre-restore-{TS}-t1"
    aside = conversation / SNAP_DIR / out["kept"]
    assert (aside / "report.md").read_text(encoding="utf-8") == "being discarded"
    assert (aside / "extra.md").exists()


@pytest.mark.parametrize("wrote_files", [True, False])
def test_a_rewind_restores_the_files_and_says_so_only_when_it_did(conversation, wrote_files):
    """A routine's run reaches the same code with no store at all. Its report then names no
    artifacts, so "nothing to put back" cannot read as "the files were restored"."""
    run_dir = conversation / "runs" / TS
    write_events(run_dir, [{"type": "header", "run_id": f"c-x:{TS}"},
                           turn(1), obs(1), turn(2), obs(2)])
    if wrote_files:
        _reply(conversation, 1, "at turn 1")
        _reply(conversation, 2, "at turn 2")
    info = rewind_transcript(run_dir, 1)
    assert info["kept_through_turn"] == 1
    if wrote_files:
        assert info["artifacts"]["from"] == f"{TS}-t1" and _report(conversation) == "at turn 1"
    else:
        assert "artifacts" not in info
