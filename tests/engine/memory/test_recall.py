"""What a run is doing is matched against what it already wrote down, and the observation's tail
names the one entry worth reading. Two stores share one scorer: the files a compaction archived
from this run, and the routine's own notes. A pointer needs a real overlap, names an entry once in
a run, holds a cooldown for its own store alone, and is never a fetch: a wrong one teaches the run
to ignore the layer (D260)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.engine.memory import recall

OAUTH = {"kind": "util", "name": "oauth-client", "args": ["refresh", "--token"],
         "say": "Refreshing the oauth token."}
UNRELATED = {"kind": "write_file", "path": "state/unrelated-thing.json", "say": "writing it"}
OBS = {"kind": "util", "exit": 0}


class _Archive:
    """The files archived from this run, under `t<turn>-` names."""

    tail = staticmethod(recall.at_observation)
    entries = staticmethod(recall.index_entries)
    seen, after = "_recalled", "_recall_after"

    @staticmethod
    def write(root, **topics):
        home = root / "history"
        home.mkdir()
        (home / "INDEX.md").write_text("# History index\n" + "".join(
            f"- `t{turn}-{name}.md` — {about}\n"
            for turn, (name, about) in enumerate(topics.items(), 12)), encoding="utf-8")
        return home


class _Notebook:
    """The routine's `.memory/` notes, whose index lines have another shape."""

    tail = staticmethod(recall.at_memory)
    entries = staticmethod(recall.memory_entries)
    seen, after = "_memrecalled", "_memrecall_after"

    @staticmethod
    def write(root, **topics):
        home = root / ".memory"
        home.mkdir()
        (home / "INDEX.md").write_text("".join(
            f"- {name}.md: {about}\n" for name, about in topics.items()), encoding="utf-8")
        return home


both_stores = pytest.mark.parametrize("store", [_Archive, _Notebook], ids=["archive", "notebook"])

TOKEN = {"oauth-token-refresh": "how the token refresh works"}


def _loop(root, *, turn=5, compacted=True):
    loop = SimpleNamespace(
        ctx=SimpleNamespace(turn=turn, run_dir=root, routine=SimpleNamespace(dir=root),
                            notes_pointed=set()),
        _history_active=compacted, _hist_rel="runs/x/history")
    recall.configure(loop)
    return loop


# --- when a pointer is given ---------------------------------------------------------------

@both_stores
def test_the_entry_the_action_is_about_is_named_once(tmp_path, store):
    """The best one alone, however many overlap; after the cooldown the same action still does not
    bring it back."""
    store.write(tmp_path, **{"weather-digest": "the digest layout"}, **TOKEN,
                **{"invoice-parsing": "the invoice parser field mapping"})
    loop = _loop(tmp_path)
    tail = store.tail(loop, OAUTH, OBS)
    assert "oauth-token-refresh" in tail and "how the token refresh works" in tail
    assert "invoice-parsing" not in tail and "weather-digest" not in tail
    loop.ctx.turn = getattr(loop, store.after)
    assert store.tail(loop, OAUTH, OBS) == ""


@both_stores
@pytest.mark.parametrize(("topics", "action"), [
    (TOKEN, UNRELATED),
    ({"read-the-state-file": "how to read a state file"},
     {"kind": "read_file", "path": "state/x.json", "say": ""}),
], ids=["no overlap", "only words every action has"])
def test_a_weak_overlap_is_silence_not_a_guess(tmp_path, store, topics, action):
    """`read`, `file` and `state` are in nearly every action, so matching on one is evidence of
    nothing."""
    store.write(tmp_path, **topics)
    assert store.tail(_loop(tmp_path), action, {"kind": action["kind"]}) == ""


@both_stores
def test_a_second_pointer_waits_for_the_store_s_cooldown(tmp_path, store):
    """A run working one topic is told once, and then of another entry on it."""
    store.write(tmp_path, **{"oauth-token-refresh": "the token refresh",
                             "oauth-scope-widening": "the oauth scope change"})
    loop = _loop(tmp_path)
    assert store.tail(loop, OAUTH, OBS) != ""
    until = getattr(loop, store.after)
    assert until > 6
    loop.ctx.turn = 6
    assert store.tail(loop, OAUTH, OBS) == ""
    loop.ctx.turn = until
    assert "oauth-scope-widening" in store.tail(loop, OAUTH, OBS)


@pytest.mark.parametrize(("first", "second"), [(_Archive, _Notebook), (_Notebook, _Archive)],
                         ids=["archive first", "notebook first"])
def test_one_store_s_pointer_does_not_silence_the_other(tmp_path, first, second):
    """An archived file says nothing about a note."""
    first.write(tmp_path, **TOKEN)
    second.write(tmp_path, **TOKEN)
    loop = _loop(tmp_path)
    assert first.tail(loop, OAUTH, OBS) != ""
    assert getattr(loop, second.seen) == set()
    assert second.tail(loop, OAUTH, OBS) != ""


def test_the_archive_waits_for_a_compaction_and_the_notebook_does_not(tmp_path):
    """Before one, everything the archive could name is still in the context. A note from last
    week is worth naming on the first turn."""
    _Archive.write(tmp_path, **TOKEN)
    _Notebook.write(tmp_path, **TOKEN)
    loop = _loop(tmp_path, compacted=False)
    assert recall.at_observation(loop, OAUTH, OBS) == ""
    assert recall.at_memory(loop, OAUTH, OBS) != ""


# --- what a pointer says -------------------------------------------------------------------

def test_an_archive_pointer_gives_the_path_and_the_turn(tmp_path):
    """The turn is only in the file's name; the text itself is not fetched."""
    _Archive.write(tmp_path, **TOKEN)
    tail = recall.at_observation(_loop(tmp_path), OAUTH, OBS)
    assert "[HISTORY:" in tail and "archived at turn 12" in tail
    assert "runs/x/history/t12-oauth-token-refresh.md" in tail and "read_file it" in tail


def test_a_note_pointer_gives_the_read_and_is_counted(tmp_path):
    """The action to copy, and a mark on the run, so that following it can be measured."""
    _Notebook.write(tmp_path, **TOKEN)
    loop = _loop(tmp_path)
    tail = recall.at_memory(loop, OAUTH, OBS)
    assert "[MEMORY:" in tail and "memory_read name=oauth-token-refresh" in tail
    assert loop.ctx.notes_pointed == {"oauth-token-refresh"}


# --- reading the indexes -------------------------------------------------------------------

@both_stores
def test_an_index_gives_its_entries_and_a_missing_one_none(tmp_path, store):
    """Each store reads the shape the engine writes for it."""
    prefix = "t12-" if store is _Archive else ""
    home = store.write(tmp_path, **TOKEN)
    assert store.entries(home) == [
        (f"{prefix}oauth-token-refresh.md", "how the token refresh works")]
    assert store.entries(tmp_path / "nope") == []


def test_an_archive_index_the_engine_did_not_write_is_not_read(tmp_path):
    """A model names files that do not exist."""
    (tmp_path / "INDEX.md").write_text("- oauth-notes: what we found\n- INDEX.md\n",
                                       encoding="utf-8")
    assert recall.index_entries(tmp_path) == []


def test_a_note_s_markers_are_not_its_subject_and_a_stale_note_is_never_named(tmp_path):
    """A date would match any turn that mentions one, and the digest tells the run not to rely on
    a note past its day. The index does not list itself."""
    (tmp_path / "INDEX.md").write_text(
        "- INDEX.md: the catalog\n"
        "- fresh.md: the oauth refresh · operator-verified 2026-10-02\n"
        "- expired.md: the oauth refresh · stale after 2020-01-01\n", encoding="utf-8")
    assert recall.memory_entries(tmp_path) == [("fresh.md", "the oauth refresh")]
