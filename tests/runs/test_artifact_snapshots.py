"""Rewinding a conversation puts its FILES back too: a bounded store of what `artifacts/` held after
each reply that wrote some, which keeps an unchanged file once, and the restore a rewind makes
from it."""

from __future__ import annotations

import os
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


def _video(conversation: Path, data: bytes = b"v" * 4096) -> Path:
    """A large deliverable that no reply after the first touches."""
    path = conversation / "artifacts" / "media" / "video.bin"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return path


def _inode(path: Path) -> int:
    return path.stat().st_ino


def test_a_file_no_reply_changed_is_kept_once_and_a_changed_one_again(conversation):
    """Twelve replies beside one large file are one copy of it, not twelve; the report each of
    them rewrote is kept per reply, as a rewind needs it."""
    _video(conversation)
    first, second, third = (_reply(conversation, n, f"draft {n}") for n in (1, 2, 3))
    inodes = {_inode(snap / "media" / "video.bin") for snap in (first, second, third)}
    assert len(inodes) == 1
    assert len({_inode(snap / "report.md") for snap in (first, second, third)}) == 3
    assert [(snap / "report.md").read_text(encoding="utf-8") for snap in (first, second, third)] \
        == ["draft 1", "draft 2", "draft 3"]


def test_a_live_file_is_never_a_snapshots_own_file(conversation):
    """A run edits its deliverables in place: a snapshot sharing the file would change with it,
    and the undo point would hold what it was meant to undo."""
    live = _video(conversation)
    first = _reply(conversation, 1, "draft")
    second = _reply(conversation, 2, "draft")
    assert _inode(live) not in {_inode(first / "media" / "video.bin"),
                                _inode(second / "media" / "video.bin")}
    with live.open("r+b") as fh:
        fh.write(b"EDITED")
    assert (second / "media" / "video.bin").read_bytes() == b"v" * 4096


def test_a_file_rewritten_to_the_same_size_is_kept_again(conversation):
    """Its modification time moved, so it is not taken for the file the last snapshot holds."""
    live = _video(conversation)
    first = _reply(conversation, 1, "draft")
    live.write_bytes(b"w" * 4096)
    os.utime(live, ns=(live.stat().st_atime_ns, live.stat().st_mtime_ns + 1_000_000_000))
    second = _reply(conversation, 2, "draft")
    assert (first / "media" / "video.bin").read_bytes() == b"v" * 4096
    assert (second / "media" / "video.bin").read_bytes() == b"w" * 4096


def test_a_file_of_another_size_is_kept_again_whatever_its_time_says(conversation):
    """A tool that puts the old modification time back does not make a changed file the old one."""
    live = _video(conversation)
    stamp = live.stat()
    first = _reply(conversation, 1, "draft")
    live.write_bytes(b"w" * 9000)
    os.utime(live, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    second = _reply(conversation, 2, "draft")
    assert (first / "media" / "video.bin").read_bytes() == b"v" * 4096
    assert (second / "media" / "video.bin").read_bytes() == b"w" * 9000


def test_pruning_an_older_snapshot_leaves_the_files_it_shared(conversation):
    _video(conversation)
    for n in range(1, KEEP + 2):
        _reply(conversation, n, f"turn {n}")
    assert not (conversation / SNAP_DIR / f"{TS}-t1").exists()
    newest = conversation / SNAP_DIR / f"{TS}-t{KEEP + 1}"
    assert (newest / "media" / "video.bin").read_bytes() == b"v" * 4096


def test_a_restore_hands_back_files_of_its_own_and_sets_aside_without_a_second_copy(conversation):
    """What comes back is edited in place from then on, so it shares nothing with the store; what
    is set aside is mostly what the last reply left, and is kept as more names for it."""
    live = _video(conversation)
    first = _reply(conversation, 1, "at turn 1")
    second = _reply(conversation, 2, "at turn 2")
    (conversation / "artifacts" / "report.md").write_text("being discarded", encoding="utf-8")
    out = artifact_snapshots.restore(conversation, 1)
    aside = conversation / SNAP_DIR / out["kept"]
    assert _inode(aside / "media" / "video.bin") == _inode(second / "media" / "video.bin")
    assert (aside / "report.md").read_text(encoding="utf-8") == "being discarded"
    assert _inode(live) != _inode(first / "media" / "video.bin")
    assert _report(conversation) == "at turn 1"
    (conversation / "artifacts" / "report.md").write_text("rewritten in place", encoding="utf-8")
    assert (first / "report.md").read_text(encoding="utf-8") == "at turn 1"


def test_what_a_rewind_set_aside_leaves_with_the_snapshot_it_is_named_for(conversation):
    """A regretted rewind is regretted soon. Kept for good, the copies of every rewind a long
    conversation made would pile up where nothing counts them."""
    _reply(conversation, 1, "at turn 1")
    (conversation / "artifacts" / "report.md").write_text("being discarded", encoding="utf-8")
    aside = conversation / SNAP_DIR / artifact_snapshots.restore(conversation, 1)["kept"]
    for n in range(2, KEEP + 1):
        _reply(conversation, n, f"turn {n}")
    assert (aside / "report.md").read_text(encoding="utf-8") == "being discarded"
    _reply(conversation, KEEP + 1, "one more")          # turn 1's snapshot is pruned with this
    assert not (conversation / SNAP_DIR / f"{TS}-t1").exists()
    assert not aside.exists()


def test_where_a_file_cannot_get_a_second_name_it_is_copied(conversation, monkeypatch):
    """A filesystem without hard links still gets its undo point, at the old price."""
    def refuse(*_a, **_kw):
        raise OSError("operation not permitted")

    _video(conversation)
    first = _reply(conversation, 1, "draft")
    monkeypatch.setattr(os, "link", refuse)
    second = _reply(conversation, 2, "draft")
    assert (second / "media" / "video.bin").read_bytes() == b"v" * 4096
    assert _inode(second / "media" / "video.bin") != _inode(first / "media" / "video.bin")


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
