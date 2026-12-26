"""A seed rule's entry that has the engine act never reaches a live rule on its own: it would act
in every routine already holding the rule, and that is the operator's to confirm."""

from __future__ import annotations

from rsched.library import seed_declarations, seed_sync

RULE = """---
effect:
  when: always
assists:
{entries}tags: [reporting]
---
# rule: r — s

body
"""
SPEAKS = ("  - id: says\n    moment: observation\n    predicate: repeated-failure\n"
          "    line: l\n")
ACTS = ("  - id: acts\n    moment: observation\n    predicate: repeated-failure\n"
        "    payload: action\n    line: l\n    perform: {kind: read_rule, name: r}\n")
OLD = ("  - id: old\n    moment: boundary\n    predicate: user-corrected\n    line: l\n")


def test_the_carry_leaves_a_performed_action_to_the_operator_and_names_it(tmp_path, monkeypatch):
    """The entry beside it, which only says something, is carried as ever; the one withheld is
    what the boot's declaration check then reports."""
    seeds, home = tmp_path / "repo" / "library-seed", tmp_path / "library"
    for root, entries in ((seeds, OLD + SPEAKS + ACTS), (home, OLD)):
        (root / "rules").mkdir(parents=True)
        (root / "rules" / "r.md").write_text(RULE.format(entries=entries), encoding="utf-8")
    monkeypatch.setattr(seed_sync, "repo_root", lambda: tmp_path / "repo")
    seed_sync.sync_seed_rule_assists(home, routines_home=tmp_path / "routines")
    live = (home / "rules" / "r.md").read_text(encoding="utf-8")
    assert "id: says" in live and "id: acts" not in live
    [row] = seed_declarations.divergences(home, seed_root=seeds)
    assert (row["doc"], row["key"]) == ("rules/r.md", "assists")
    # nothing but the withheld entry left: no edit, no commit, at any later boot
    assert seed_sync.sync_seed_rule_assists(home, routines_home=tmp_path / "routines") == []
