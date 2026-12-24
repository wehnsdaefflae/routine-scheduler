"""The add-only seed sync is right for PROSE and cannot carry a DECLARATION the engine reads, so a live library doc's `requires:` / `assists:` can sit stale indefinitely with nothing saying so — this pins the read-only boot detector that finally says it: which keys are compared and which are the operator's to edit freely, the two directions worth reporting (`stale`, `missing`) against the `extra` one that is not, that an entry list differing only in ORDER is NOT a divergence (the live library's own first report was exactly that false positive), that a real change is still caught, and that the row is latched to one a day because a stale declaration is a standing condition rather than an incident."""

from __future__ import annotations

from pathlib import Path

from helpers import health_events
from rsched.health import health_vocab, health_vocab_library
from rsched.library import seed_declarations as sd

_RULE = """---
tags: [a, b]
assists:
  - id: on-a-thing
    moment: run-end
    line: say it
---
# rule: a-rule — a summary

The prose.
"""


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _pair(tmp_path: Path, seed_text: str, live_text: str, rel: str = "rules/a-rule.md"):
    """A seed tree and a live library holding the same doc with different text."""
    seed, live = tmp_path / "seed", tmp_path / "live"
    _write(seed, rel, seed_text)
    _write(live, rel, live_text)
    return seed, live


# ---- which keys are compared ---------------------------------------------------------------

def test_only_the_engine_read_keys_are_compared():
    """The operator's own text is not this detector's business: a key absent from DECLARED_KEYS
    may differ freely, which is what keeps these documents user-editable."""
    assert "assists" in sd.DECLARED_KEYS["rules"]
    assert "requires" in sd.DECLARED_KEYS["permissions"]
    assert "tags" not in sd.DECLARED_KEYS["rules"]
    assert "effect" not in sd.DECLARED_KEYS["permissions"]


def test_a_doc_whose_prose_differs_is_not_a_divergence(tmp_path):
    seed, live = _pair(tmp_path, _RULE, _RULE.replace("The prose.", "His own edited prose."))
    assert sd.divergences(live, seed_root=seed) == []


def test_a_differing_non_declaration_key_is_not_a_divergence(tmp_path):
    seed, live = _pair(tmp_path, _RULE, _RULE.replace("tags: [a, b]", "tags: [a, b, c]"))
    assert sd.divergences(live, seed_root=seed) == []


# ---- the two directions worth reporting, and the one that is not ---------------------------

def test_a_declaration_the_live_copy_lacks_is_reported_as_missing(tmp_path):
    """The shape that cost three releases: the seed declared assists, the live copy declared
    none, so three wired hook points fired against ZERO candidates."""
    bare = "---\ntags: [a]\n---\n# rule: a-rule — a summary\n\nThe prose.\n"
    seed, live = _pair(tmp_path, _RULE, bare)
    (row,) = sd.divergences(live, seed_root=seed)
    assert (row["doc"], row["key"], row["kind"]) == ("rules/a-rule.md", "assists", sd.MISSING)
    assert row["seed"][0]["id"] == "on-a-thing"
    assert "live" not in row                       # there is no live value to show


def test_a_declaration_whose_value_differs_is_reported_as_stale(tmp_path):
    seed, live = _pair(tmp_path, _RULE, _RULE.replace("line: say it", "line: say something else"))
    (row,) = sd.divergences(live, seed_root=seed)
    assert (row["key"], row["kind"]) == ("assists", sd.STALE)
    assert row["seed"][0]["line"] == "say it"
    assert row["live"][0]["line"] == "say something else"


def test_a_declaration_only_the_live_copy_carries_is_not_reported(tmp_path):
    """`extra` is deliberately not a divergence: an operator — or the per-entry assists sync —
    may legitimately add a declaration the seed never carried, and reporting it would leave
    every instance permanently dirty."""
    bare = "---\ntags: [a]\n---\n# rule: a-rule — a summary\n\nThe prose.\n"
    seed, live = _pair(tmp_path, bare, _RULE)
    assert sd.divergences(live, seed_root=seed) == []


def test_a_doc_the_live_library_does_not_have_is_skipped(tmp_path):
    """The file sync owns installing a missing doc, and a doc the operator DELETED must stay
    deleted — so an absent file is not drift."""
    seed, live = tmp_path / "seed", tmp_path / "live"
    _write(seed, "rules/a-rule.md", _RULE)
    (live / "rules").mkdir(parents=True)
    assert sd.divergences(live, seed_root=seed) == []


# ---- the false positive the live library itself produced ------------------------------------

def test_entry_lists_differing_only_in_order_are_the_same_declaration(tmp_path):
    """MEASURED: the first run of this detector against the real library reported
    `evidence-discipline`'s assists stale, and the two blocks held the same four entries in a
    different ORDER. Each entry is a candidate a hook point evaluates BY ID and nothing reads
    them positionally, so that is one declaration, not two. A detector whose first report is
    noise teaches its reader to skip the row."""
    two = _RULE.replace("""assists:
  - id: on-a-thing
    moment: run-end
    line: say it""", """assists:
  - id: first
    moment: run-end
    line: one
  - id: second
    moment: spawn
    line: two""")
    swapped = _RULE.replace("""assists:
  - id: on-a-thing
    moment: run-end
    line: say it""", """assists:
  - id: second
    moment: spawn
    line: two
  - id: first
    moment: run-end
    line: one""")
    seed, live = _pair(tmp_path, two, swapped)
    assert sd.divergences(live, seed_root=seed) == []


def test_a_reordered_list_that_is_also_changed_is_still_caught(tmp_path):
    """The excuse is for ORDER alone: a dropped entry or an edited line must still report, or
    the fix for the false positive would have hidden the defect it was built to find."""
    assert sd._comparable([{"id": "a", "x": 1}]) != sd._comparable([{"id": "a", "x": 9}])
    assert sd._comparable([{"id": "a"}, {"id": "b"}]) != sd._comparable([{"id": "a"}])


def test_a_plain_list_keeps_its_order_in_the_comparison():
    """Only an id-carrying ENTRY list is order-free. A `requires.utils` list is plain, and an
    ordered declaration whose order means something must not be silently excused."""
    assert sd._comparable(["a", "b"]) != sd._comparable(["b", "a"])


# ---- robustness: a detector may never break a boot -----------------------------------------

def test_a_doc_whose_yaml_is_broken_reads_as_no_declarations(tmp_path):
    """`library_doc_unreadable` is that defect's own event. Here the lenient parser means a
    bad edit cannot make the detector raise — and the doc simply declares nothing."""
    seed, live = _pair(tmp_path, _RULE, "---\nassists: [oh: no: yes\n---\n# rule: x — y\n")
    rows = sd.divergences(live, seed_root=seed)
    assert [r["kind"] for r in rows] == [sd.MISSING]


def test_report_files_one_row_naming_every_doc_and_key(tmp_path):
    bare = "---\ntags: [a]\n---\n# rule: a-rule — a summary\n\nThe prose.\n"
    seed, live = _pair(tmp_path, _RULE, bare)
    routines = tmp_path / "routines"
    (routines / ".control").mkdir(parents=True)

    assert sd.report(live, routines_home=routines, seed_root=seed) == 1
    (row,) = health_events(routines, event=sd.EVENT)
    assert row["routine"] == "" and row["run_id"] == ""      # an instance fact
    assert row["docs"] == 1
    assert row["keys"] == ["assists"]
    assert "rules/a-rule.md:assists (missing)" in row["detail"]
    assert "1 live library declaration differs" in row["detail"]


def test_a_clean_library_files_nothing(tmp_path):
    seed, live = _pair(tmp_path, _RULE, _RULE)
    routines = tmp_path / "routines"
    (routines / ".control").mkdir(parents=True)
    assert sd.report(live, routines_home=routines, seed_root=seed) == 0
    assert health_events(routines, event=sd.EVENT) == []


def test_the_row_is_latched_to_one_a_day_because_the_condition_stands(tmp_path):
    """A stale declaration is true until somebody edits a file, so a second boot must not file
    a second row: without the latch the stream would count daemon restarts, measured elsewhere
    at four copies of one day's fact."""
    bare = "---\ntags: [a]\n---\n# rule: a-rule — a summary\n\nThe prose.\n"
    seed, live = _pair(tmp_path, _RULE, bare)
    routines = tmp_path / "routines"
    (routines / ".control").mkdir(parents=True)

    assert sd.report(live, routines_home=routines, seed_root=seed) == 1
    assert sd.report(live, routines_home=routines, seed_root=seed) == 1   # still reported back
    assert len(health_events(routines, event=sd.EVENT)) == 1              # but filed once


# ---- the vocabulary, and the split that made room for the name -----------------------------

def test_the_event_is_registered_and_documented():
    assert sd.EVENT in health_vocab.EVENTS
    assert f"{sd.EVENT}:" in (health_vocab_library.__doc__ or "")


def test_the_joined_vocabulary_still_holds_every_library_name():
    """The split's own guard: a join that dropped the family would take its documented names out
    of the one list every reader filters on — invisibly, since nothing else imports them."""
    assert health_vocab_library.EVENTS
    for name in health_vocab_library.EVENTS:
        assert name in health_vocab.EVENTS, name
    assert len(set(health_vocab.EVENTS)) == len(health_vocab.EVENTS), "a name is joined twice"


def test_the_moved_paragraphs_moved_with_their_names():
    """Prose and name must not part company: each moved name is documented where it is exported
    and nowhere else, or the vocabulary becomes unreadable in two directions at once."""
    family_doc = health_vocab_library.__doc__ or ""
    main_doc = health_vocab.__doc__ or ""
    for name in health_vocab_library.EVENTS:
        assert f"{name}:" in family_doc, name
        assert f"{name}:" not in main_doc, f"{name} is documented in two places"
    assert "health_vocab_library.py" in main_doc        # the pointer the reader follows
