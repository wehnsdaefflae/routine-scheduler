"""The daemon says when a live library document's `requires:` or `assists:` differs from the seed's:
the add-only sync keeps the operator's prose and so cannot carry a declaration the engine reads. An
added or merely reordered entry is no difference, nor is a reworded assist `line` — prose the seed
holds generic — and the finding is filed once a day."""

from __future__ import annotations

from pathlib import Path

from helpers import health_events
from rsched.health import vocab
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
    """A hook point whose declaration never arrived fires against no candidate, and nothing else
    says so."""
    bare = "---\ntags: [a]\n---\n# rule: a-rule — a summary\n\nThe prose.\n"
    seed, live = _pair(tmp_path, _RULE, bare)
    (row,) = sd.divergences(live, seed_root=seed)
    assert (row["doc"], row["key"], row["kind"]) == ("rules/a-rule.md", "assists", sd.MISSING)
    assert row["seed"][0]["id"] == "on-a-thing"
    assert "live" not in row                       # there is no live value to show


def test_a_declaration_whose_value_differs_is_reported_as_stale(tmp_path):
    """Keyed on WIRING — the moment an entry fires at, which no prose excuse covers."""
    seed, live = _pair(tmp_path, _RULE, _RULE.replace("moment: run-end", "moment: boundary"))
    (row,) = sd.divergences(live, seed_root=seed)
    assert (row["key"], row["kind"]) == ("assists", sd.STALE)
    assert row["seed"][0]["moment"] == "run-end"
    assert row["live"][0]["moment"] == "boundary"


def test_a_reworded_line_is_not_a_divergence(tmp_path):
    """The `line` is the sentence the model reads, and the seed holds it deliberately generic:
    it carries no instance's routine names, while a live library's says who does the work. So a
    differing line is the intended state, no sync can converge it, and reporting it files the
    same row every night until a real rewiring arrives in noise nobody reads."""
    seed, live = _pair(tmp_path, _RULE, _RULE.replace("line: say it", "line: say something else"))
    assert sd.divergences(live, seed_root=seed) == []


def test_an_entry_that_lost_its_line_is_still_a_divergence(tmp_path):
    """Presence is wiring: an assist with no line fires and shows the model nothing."""
    seed, live = _pair(tmp_path, _RULE, _RULE.replace("line: say it", 'line: ""'))
    (row,) = sd.divergences(live, seed_root=seed)
    assert (row["key"], row["kind"]) == ("assists", sd.STALE)


def test_an_entry_that_gained_a_perform_is_still_a_divergence(tmp_path):
    """`perform` is an action the engine RUNS, never prose."""
    gained = _RULE.replace("line: say it", "line: say it\n    perform: {kind: do_nothing}")
    seed, live = _pair(tmp_path, _RULE, gained)
    (row,) = sd.divergences(live, seed_root=seed)
    assert (row["key"], row["kind"]) == ("assists", sd.STALE)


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


# ---- order is no difference -----------------------------------------------------------------

def test_entry_lists_differing_only_in_order_are_the_same_declaration(tmp_path):
    """Each entry is evaluated BY ID and nothing reads them by position."""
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
    """The excuse is for ORDER alone."""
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
    """A stale declaration is true until somebody edits a file; without the latch the stream would
    count daemon restarts."""
    bare = "---\ntags: [a]\n---\n# rule: a-rule — a summary\n\nThe prose.\n"
    seed, live = _pair(tmp_path, _RULE, bare)
    routines = tmp_path / "routines"
    (routines / ".control").mkdir(parents=True)

    assert sd.report(live, routines_home=routines, seed_root=seed) == 1
    assert sd.report(live, routines_home=routines, seed_root=seed) == 1   # still reported back
    assert len(health_events(routines, event=sd.EVENT)) == 1              # but filed once


# ---- the vocabulary ------------------------------------------------------------------------

LIBRARY_EVENTS = ("library_doc_unreadable", "child_recipe_unavailable", "seed_declarations_stale")


def test_the_event_is_registered_and_documented():
    assert sd.EVENT in vocab.EVENTS
    assert vocab.EVENTS[sd.EVENT].doc.strip()


def test_the_vocabulary_holds_every_library_name():
    """What goes wrong with the live library is filed by three different modules, so its names
    reach the one list every reader filters on only by being spelled there."""
    for name in LIBRARY_EVENTS:
        assert name in vocab.EVENTS, name
        assert vocab.EVENTS[name].doc.strip(), name
