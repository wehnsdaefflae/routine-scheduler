"""D241's budget rename on the documents the first migration could not reach
(`migrate_pattern_budgets`): `patterns/apply.routine_yaml` copies a pattern's `budgets` block
verbatim into a new routine's config and `config/routine_scrub` then DROPS a key it does not
know, so a pattern left on the retired spelling keeps minting routines whose deliberate ceiling
silently becomes the default — these pin what makes rewriting documents people read defensible:
only a `key:` line, prose untouched, every home covered, and exactly once.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import yaml

from rsched.migrate_pattern_budgets import RECORD, run_migration

PATTERN = """\
title: Mirror sync
summary: One mirror, kept in step
workflow: sync-a-mirror
settings:
  budgets:
    max_turns: 40
    max_subrun_depth: 0
    max_subruns: 0
when: |
  Earlier versions of this document spelled the key max_subruns; that sentence is prose.
"""

CONFIG = """\
# the operator's own comment about max_subruns, which is prose and stays
budgets:
  max_turns: 100
  max_subrun_depth: 2
  max_subruns: 12
retention:
  keep_runs: 30
"""


def _server(tmp_path: Path) -> SimpleNamespace:
    for name in ("routines", "conversations", "background", "libraries"):
        (tmp_path / name).mkdir()
    (tmp_path / "libraries" / "patterns").mkdir()
    return SimpleNamespace(routines_home=tmp_path / "routines",
                           conversations_home=tmp_path / "conversations",
                           background_home=tmp_path / "background",
                           libraries_home=tmp_path / "libraries")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_an_installed_pattern_carries_the_new_budget_names(tmp_path):
    server = _server(tmp_path)
    p = server.libraries_home / "patterns" / "mirror-sync.yaml"
    _write(p, PATTERN)

    record = run_migration(server)

    budgets = yaml.safe_load(p.read_text())["settings"]["budgets"]
    assert budgets == {"max_turns": 40, "max_child_depth": 0, "max_child_runs": 0}, budgets
    assert record["keys_renamed"] == 2
    assert str(p) in record["files_changed"]


def test_prose_that_mentions_a_retired_key_is_left_alone(tmp_path):
    """The deliberate 0 is what this document is FOR, and the sentence about the old spelling is
    a statement about the past — a rewrite that touched it would be a ledger lying about itself.
    """
    server = _server(tmp_path)
    p = server.libraries_home / "patterns" / "mirror-sync.yaml"
    _write(p, PATTERN)

    run_migration(server)

    assert "spelled the key max_subruns" in p.read_text()


def test_every_home_is_covered_so_a_minted_routine_is_repaired_too(tmp_path):
    """`science-freebie-hunter` was created from a stale pattern after the first migration had
    converged, so its own config carries the retired keys: the fix has to reach both.
    """
    server = _server(tmp_path)
    _write(server.libraries_home / "patterns" / "watcher.yaml", PATTERN)
    minted = server.routines_home / "science-freebie-hunter" / "routine.yaml"
    _write(minted, CONFIG)
    convo = server.conversations_home / "chat-1" / "routine.yaml"
    _write(convo, CONFIG)

    record = run_migration(server)

    for path in (minted, convo):
        budgets = yaml.safe_load(path.read_text())["budgets"]
        assert budgets == {"max_turns": 100, "max_child_depth": 2, "max_child_runs": 12}, path
    assert "max_subruns, which is prose" in minted.read_text()
    assert record["keys_renamed"] == 6


def test_it_runs_once_and_then_does_nothing(tmp_path):
    server = _server(tmp_path)
    p = server.libraries_home / "patterns" / "watcher.yaml"
    _write(p, PATTERN)

    first = run_migration(server)
    second = run_migration(server)

    assert first is not None
    assert second is None, "the record on disk is what stops a one-shot from running again"
    assert (Path(server.routines_home) / RECORD).is_file()


def test_a_document_already_on_the_new_names_is_not_rewritten(tmp_path):
    """The seed is already correct, so a fresh instance installs correct patterns: this must
    find nothing to do there rather than churn the file or count a change.
    """
    server = _server(tmp_path)
    p = server.libraries_home / "patterns" / "watcher.yaml"
    _write(p, PATTERN.replace("max_subrun_depth", "max_child_depth")
                     .replace("max_subruns", "max_child_runs"))
    before = p.read_text()

    record = run_migration(server)

    assert p.read_text() == before
    assert record["keys_renamed"] == 0
    assert record["files_changed"] == []


def test_an_unwritable_file_is_reported_and_the_boot_survives(tmp_path):
    """A boot migration that raises takes the daemon down over a file it had nothing to do."""
    server = _server(tmp_path)
    p = server.libraries_home / "patterns" / "watcher.yaml"
    _write(p, PATTERN)
    p.chmod(0o444)
    p.parent.chmod(0o555)
    try:
        record = run_migration(server)
    finally:
        p.parent.chmod(0o755)
        p.chmod(0o644)

    assert record["unwritable"] == [str(p)]
    assert record["keys_renamed"] == 0


def test_the_live_seed_patterns_are_all_on_the_new_names(tmp_path):
    """The regression pin with teeth: the library seed is the source every fresh instance copies,
    so a seed pattern on a retired spelling would re-introduce exactly this drift for the next
    instance — where no migration is left to repair it.
    """
    seed = Path(__file__).resolve().parents[1] / "library-seed" / "patterns"
    stale = [p.name for p in sorted(seed.glob("*.yaml"))
             if "max_subrun" in p.read_text(encoding="utf-8")]
    assert stale == [], stale
