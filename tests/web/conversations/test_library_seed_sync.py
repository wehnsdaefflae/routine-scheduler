"""The library docs a daemon start adds from the seed, and the ones it must not bring back."""

from __future__ import annotations


def test_sync_seed_library_docs(tmp_path):
    from rsched.core.paths import repo_root
    from rsched.library.seed_sync import sync_seed_library_docs

    lib = tmp_path / "lib"
    (lib / "workflows").mkdir(parents=True)
    (lib / "rules").mkdir()
    (lib / "rules" / "ask-policy.md").write_text("local edit — must survive")
    n = sync_seed_library_docs(lib, routines_home=tmp_path)
    assert n > 0
    assert (lib / "workflows" / "converse.py").exists()
    assert (lib / "rules" / "git-checkpoint.md").exists()
    assert (lib / "rules" / "ask-policy.md").read_text() == "local edit — must survive"
    for seed in sorted((repo_root() / "library-seed" / "patterns").glob("*.yaml")):
        assert (lib / "patterns" / seed.name).exists()               # patterns top up too
    assert sync_seed_library_docs(lib, routines_home=tmp_path) == 0                          # idempotent


def test_sync_seed_library_docs_tolerates_a_seed_kind_with_no_directory(tmp_path, monkeypatch):
    """The sync runs at every daemon start, before anything could repair the tree, so a missing
    kind is skipped."""
    import rsched.library.seed_sync as seed_sync_mod

    seed = tmp_path / "repo"
    (seed / "library-seed" / "rules").mkdir(parents=True)
    (seed / "library-seed" / "rules" / "only.md").write_text("# rule: only — x\n")
    monkeypatch.setattr(seed_sync_mod, "repo_root", lambda: seed)
    lib = tmp_path / "lib"
    lib.mkdir()
    assert seed_sync_mod.sync_seed_library_docs(lib, routines_home=tmp_path) == 1
    assert (lib / "rules" / "only.md").exists()
    assert not (lib / "patterns").exists()


def test_sync_seed_library_docs_never_resurrects_a_deleted_doc(tmp_path):
    """A doc the operator deleted is missing too. The library's git history tells the two apart;
    without it every restart would bring the doc back and push it."""
    from rsched.git import libgit
    from rsched.library.seed_sync import sync_seed_library_docs
    from rsched.utils import library

    lib = tmp_path / "lib"
    library.ensure_library(lib)
    assert sync_seed_library_docs(lib, routines_home=tmp_path) > 0
    libgit.commit(lib, "seed", routines_home=None)

    (lib / "rules" / "git-checkpoint.md").unlink()
    libgit.commit(lib, "delete rules/git-checkpoint.md via web",
                  paths=["rules/git-checkpoint.md"], routines_home=None)

    assert sync_seed_library_docs(lib, routines_home=tmp_path) == 0
    assert not (lib / "rules" / "git-checkpoint.md").exists()


def test_a_library_with_a_text_of_the_same_slug_keeps_every_one_of_its_own(tmp_path):
    """The live library an instance edited for months already holds the slugs a release seeds."""
    from rsched.core.paths import repo_root
    from rsched.library.seed_sync import sync_seed_library_docs, sync_seed_rule_assists

    seed, lib = repo_root() / "library-seed", tmp_path / "lib"
    held = [*(seed / "rules").glob("*.md"), *(seed / "playbooks").glob("*/MAIN.md")]
    for path in held:
        own = lib / path.relative_to(seed)
        own.parent.mkdir(parents=True, exist_ok=True)
        own.write_text("no frontmatter, only this instance's words\n")
    sync_seed_library_docs(lib, routines_home=tmp_path)
    sync_seed_rule_assists(lib, routines_home=tmp_path)
    changed = [path.relative_to(seed).as_posix() for path in held
               if (lib / path.relative_to(seed)).read_text()
               != "no frontmatter, only this instance's words\n"]
    assert changed == []
    assert not (lib / "playbooks" / "scheduler-change" / "test-traps.md").exists()


def test_the_seed_reminders_fill_an_empty_store_and_never_join_one_in_use(tmp_path):
    """A universal reminder holds actions in every routine at once, and one that joins a store in
    use needs the operator's approval, which a daemon start cannot ask for."""
    from rsched.library.seed_sync import sync_seed_library_docs
    from rsched.reminders import curated

    fresh, used = tmp_path / "fresh", tmp_path / "used"
    fresh.mkdir()
    sync_seed_library_docs(fresh, routines_home=tmp_path)
    shipped = curated.load_global(fresh / "reminders")
    assert len(shipped) == 8

    (used / "reminders").mkdir(parents=True)
    own = used / "reminders" / "rem-own-1.json"
    own.write_text('{"id": "rem-own-1", "regex": "^wait ", "reach": "universal"}')
    sync_seed_library_docs(used, routines_home=tmp_path)
    assert [p.name for p in (used / "reminders").glob("*.json")] == ["rem-own-1.json"]
    assert (used / "rules" / "scope-of-a-go.md").exists()      # the rest still tops up


def test_a_seed_reminder_the_operator_removed_stays_removed(tmp_path, monkeypatch):
    """With the store empty again the first-fill rule alone would bring it back."""
    import rsched.library.seed_sync as seed_sync_mod
    from rsched.git import libgit

    seed, lib = tmp_path / "repo" / "library-seed" / "reminders", tmp_path / "lib"
    seed.mkdir(parents=True)
    (seed / "rem-one.json").write_text("{}")
    monkeypatch.setattr(seed_sync_mod, "repo_root", lambda: tmp_path / "repo")
    lib.mkdir()
    libgit.init_repo(lib, first_commit="library")
    assert seed_sync_mod.sync_seed_library_docs(lib, routines_home=tmp_path) == 1

    (lib / "reminders" / "rem-one.json").unlink()
    libgit.commit(lib, "remove it", paths=["reminders/rem-one.json"], routines_home=None)
    assert seed_sync_mod.sync_seed_library_docs(lib, routines_home=tmp_path) == 0
    assert not (lib / "reminders" / "rem-one.json").exists()
