"""A routine's `.memory/` notes sit in every run's digest as INDEX lines whether anyone consults them or not — 26% of runs in routines with five or more notes read NO note at all — so D260 gives the relevance layer the notebook as a SECOND store over the same scorer: one note, above the same floor, once per cooldown, as a pointer rather than a fetch; a note the index files as stale is never pointed at, the two stores never silence each other, and whether a pointer was FOLLOWED is counted, because the design says to measure that before widening the layer."""

import json
from types import SimpleNamespace

from rsched.engine.memory import notereads, recall


def _notebook(tmp_path, *entries) -> SimpleNamespace:
    """A routine dir whose `.memory/INDEX.md` carries `entries` in the engine's own shape."""
    mem = tmp_path / ".memory"
    mem.mkdir(parents=True, exist_ok=True)
    lines = []
    for name, about in entries:
        (mem / name).write_text("the note body\n", encoding="utf-8")
        lines.append(f"- {name}: {about}")
    (mem / "INDEX.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return mem


def _loop(tmp_path, *, turn=3, after=0):
    ctx = SimpleNamespace(turn=turn, run_dir=tmp_path / "run",
                          routine=SimpleNamespace(dir=tmp_path), notes_read=set(),
                          notes_pointed=set())   # a declared field since F1063 step 3
    return SimpleNamespace(ctx=ctx, _history_active=False, _recalled=set(), _recall_after=0,
                           _memrecalled=set(), _memrecall_after=after, _hist_rel="runs/x/history")


_ACTION = {"kind": "util", "name": "oauth-client", "args": ["refresh", "--token"],
           "say": "Refreshing the oauth token."}
_OBS = {"kind": "util", "exit": 0}


# --- reading the memory index ----------------------------------------------------------------

def test_memory_entries_parses_the_index_the_engine_writes(tmp_path):
    """The two stores' index lines have DIFFERENT shapes — the history index is
    ``- `name.md` — about`` and the notebook's is `- name.md: about` — so the history parser
    reads nothing here and this one is its own."""
    mem = _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"),
                    ("invoice-parsing.md", "the invoice parser field mapping"))
    assert recall.memory_entries(mem) == [
        ("oauth-token-refresh.md", "how the token refresh works"),
        ("invoice-parsing.md", "the invoice parser field mapping")]


def test_a_missing_notebook_yields_nothing(tmp_path):
    assert recall.memory_entries(tmp_path / "nope") == []


def test_the_index_line_itself_is_never_an_entry(tmp_path):
    mem = _notebook(tmp_path, ("a-note.md", "about a thing"))
    (mem / "INDEX.md").write_text("- INDEX.md: the catalog\n- a-note.md: about a thing\n",
                                  encoding="utf-8")
    assert [name for name, _ in recall.memory_entries(mem)] == ["a-note.md"]


def test_the_freshness_markers_are_stripped_from_the_about(tmp_path):
    """A marker rendered onto the line (`operator-verified 2026-10-02`) is metadata, not
    subject: scoring against it would match any turn that mentioned a date."""
    mem = _notebook(tmp_path, ("a-note.md", "about the oauth refresh"))
    (mem / "INDEX.md").write_text(
        "- a-note.md: about the oauth refresh · operator-verified 2026-10-02\n", encoding="utf-8")
    (name, about) = recall.memory_entries(mem)[0]
    assert (name, about) == ("a-note.md", "about the oauth refresh")


def test_a_note_past_its_stale_after_is_never_pointed_at(tmp_path):
    """The digest already files such a note under its own heading as not to be trusted. A
    pointer at it would send the run to read exactly what it was told not to rely on, which is
    the most expensive possible way to spend this layer's credibility."""
    mem = _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"))
    (mem / "INDEX.md").write_text(
        "- oauth-token-refresh.md: how the token refresh works · stale after 2020-01-01\n",
        encoding="utf-8")
    assert recall.memory_entries(mem) == []
    assert recall.at_memory(_loop(tmp_path), _ACTION, _OBS) == ""


# --- the pointer -----------------------------------------------------------------------------

def test_the_tail_names_the_note_and_how_to_read_it(tmp_path):
    _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works."),
              ("invoice-parsing.md", "the invoice parser field mapping."))
    loop = _loop(tmp_path)
    tail = recall.at_memory(loop, _ACTION, _OBS)
    assert "[MEMORY:" in tail
    assert "oauth-token-refresh" in tail
    assert "how the token refresh works" in tail
    assert "memory_read name=oauth-token-refresh" in tail     # a pointer, never a fetch
    assert "invoice-parsing" not in tail                      # ONE note, the best one


def test_a_weak_overlap_is_silence_not_a_guess(tmp_path):
    """Same floor as the archive store, for the same reason: a wrong pointer teaches the run to
    ignore the layer, which is worse than saying nothing."""
    _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"))
    assert recall.at_memory(_loop(tmp_path),
                            {"kind": "write_file", "path": "state/unrelated-thing.json",
                             "say": "writing it"}, {"kind": "write_file"}) == ""


def test_a_note_already_named_is_not_named_again_in_the_run(tmp_path):
    _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"))
    loop = _loop(tmp_path)
    assert recall.at_memory(loop, _ACTION, _OBS) != ""
    loop.ctx.turn = loop._memrecall_after
    assert recall.at_memory(loop, _ACTION, _OBS) == ""       # the cooldown passed; the note is spent


def test_the_cooldown_holds_between_pointers(tmp_path):
    _notebook(tmp_path, ("oauth-token-refresh.md", "the token refresh"),
              ("oauth-scope-widening.md", "the oauth scope change"))
    loop = _loop(tmp_path, turn=5)
    assert recall.at_memory(loop, _ACTION, _OBS) != ""
    assert loop._memrecall_after > 5
    loop.ctx.turn = 6
    assert recall.at_memory(loop, _ACTION, _OBS) == ""
    loop.ctx.turn = loop._memrecall_after
    assert recall.at_memory(loop, _ACTION, _OBS) != ""


def test_the_notebook_needs_no_compaction_to_be_pointed_at(tmp_path):
    """Unlike the archive, the notebook exists from the run's first turn — a run that never
    compacts must still be reminded of what it wrote down last week."""
    _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"))
    loop = _loop(tmp_path)
    assert loop._history_active is False
    assert recall.at_memory(loop, _ACTION, _OBS) != ""


def test_the_two_stores_keep_separate_cooldowns(tmp_path):
    """One store's pointer must not silence the other's: an archived file says nothing about a
    note, and a shared cooldown would make whichever fired first hide the other for 8 turns."""
    _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"))
    loop = _loop(tmp_path)
    assert recall.at_memory(loop, _ACTION, _OBS) != ""
    assert loop._memrecall_after > 0
    assert loop._recall_after == 0                  # the archive layer is untouched
    assert loop._recalled == set()


def test_configure_initializes_both_stores(tmp_path):
    loop = SimpleNamespace()
    recall.configure(loop)
    assert loop._recalled == set() and loop._recall_after == 0
    assert loop._memrecalled == set() and loop._memrecall_after == 0


# --- the measurement D260 asks for ------------------------------------------------------------

def _follows(mem) -> dict:
    """How often the memory pointer was FOLLOWED, summed over the record's rows."""
    notes = json.loads((mem / notereads.SIDECAR).read_text(encoding="utf-8"))["notes"].values()
    rows = [row for row in notes if row.get("pointed")]
    return {"pointed": sum(row["pointed"] for row in rows),
            "read": sum(row.get("pointed_read", 0) for row in rows), "notes": len(rows)}


def test_a_pointer_is_recorded_against_the_run(tmp_path):
    _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"))
    loop = _loop(tmp_path)
    assert recall.at_memory(loop, _ACTION, _OBS) != ""
    assert loop.ctx.notes_pointed == {"oauth-token-refresh"}


def test_the_close_out_counts_the_pointer_and_whether_it_was_followed(tmp_path):
    """The figure the design asks for before widening the layer: not how often it fires, but
    how often its pointer is FOLLOWED."""
    mem = _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"),
                    ("invoice-parsing.md", "the invoice parser field mapping"))
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path),
                          notes_read={"oauth-token-refresh"},
                          notes_pointed={"oauth-token-refresh", "invoice-parsing"})
    notereads.record(ctx)

    follows = _follows(mem)
    assert follows == {"pointed": 2, "read": 1, "notes": 2}


def test_a_note_nobody_pointed_at_is_absent_from_the_follow_reading(tmp_path):
    mem = _notebook(tmp_path, ("oauth-token-refresh.md", "how the token refresh works"))
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path),
                          notes_read={"oauth-token-refresh"}, notes_pointed=set())
    notereads.record(ctx)
    assert _follows(mem) == {"pointed": 0, "read": 0, "notes": 0}


def test_a_run_that_was_never_pointed_at_anything_still_records(tmp_path):
    """A run pointed at nothing still files its count. `notes_pointed` is a DECLARED field
    since F1063 step 3 — empty, never absent — so the close-out reads it straight."""
    mem = _notebook(tmp_path, ("a-note.md", "about a thing"))
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path), notes_read=set(),
                          notes_pointed=set())
    notereads.record(ctx)
    assert _follows(mem) == {"pointed": 0, "read": 0, "notes": 0}
    assert notereads.unread(mem, runs=0) == ["a-note"]


def test_the_counts_accumulate_across_runs(tmp_path):
    mem = _notebook(tmp_path, ("a-note.md", "about a thing"))
    for read in ({"a-note"}, set(), {"a-note"}):
        notereads.record(SimpleNamespace(routine=SimpleNamespace(dir=tmp_path),
                                         notes_read=read, notes_pointed={"a-note"}))
    assert _follows(mem) == {"pointed": 3, "read": 2, "notes": 1}
