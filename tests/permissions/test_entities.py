"""The grant-entity vocabulary: id parsing per class, fs canonicalization, the
never-grantable credential stores, and the routine.yaml `grants:` normalization rules
(true rows only where no native switch exists)."""

from pathlib import Path

from rsched.permissions import availability, entities, fsroots


def test_parse_entity_accepts_every_class():
    assert entities.parse_entity("action:write_util") == ("action", "write_util")
    assert entities.parse_entity("util:discord") == ("util", "discord")
    assert entities.parse_entity("secret:FOO_KEY") == ("secret", "FOO_KEY")
    assert entities.parse_entity("connection:google") == ("connection", "google")
    assert entities.parse_entity("machine:work-laptop") == ("machine", "work-laptop")
    assert entities.parse_entity("runs:last") == ("runs", "last")
    assert entities.parse_entity("runs:all") == ("runs", "all")
    assert entities.parse_entity("recreate:doomed-util") == ("recreate", "doomed-util")


def test_parse_entity_rejects_malformed_ids():
    assert entities.parse_entity("write_util") is None            # no class
    assert entities.parse_entity("nonsense:x") is None            # unknown class
    assert entities.parse_entity("action:util") is None           # base kind, not gated
    assert entities.parse_entity("action:no-such-kind") is None
    assert entities.parse_entity("util:Not A Slug") is None
    assert entities.parse_entity("secret:not-a-var!") is None
    assert entities.parse_entity("runs:sometimes") is None        # not a depth level
    assert entities.parse_entity("workflows:generate") is None    # no such class
    assert entities.parse_entity("util:") is None
    assert entities.parse_entity(42) is None
    assert entities.parse_entity(None) is None


def test_fs_entities_canonicalize_to_absolute_paths():
    cls, name = entities.parse_entity("fs-write:~/project")
    assert cls == "fs-write" and Path(name).is_absolute() and "~" not in name
    # the same directory always yields the same id
    assert entities.parse_entity("fs-write:~/project") == entities.parse_entity(
        f"fs-write:{Path('~/project').expanduser()}")


def test_never_grantable_fs_guards_the_credential_stores():
    assert fsroots.never_grantable_fs("~/.ssh")
    assert fsroots.never_grantable_fs("~/.ssh/id_ed25519")          # inside
    assert fsroots.never_grantable_fs("~")                          # contains them
    assert fsroots.never_grantable_fs("~/.config/routine-scheduler/secrets.env")
    assert not fsroots.never_grantable_fs("~/projects/site")


def test_a_symlink_to_a_credential_store_is_the_store(tmp_path, monkeypatch):
    """A granted root becomes a Landlock rule by OPENING it, and opening follows symlinks —
    so a root at `/tmp/x` linking to `~/.ssh` mounts `~/.ssh`. `/tmp` is writable inside every
    jail: a util could plant the link and the run request the innocuous-looking path. So the
    guard compares what the path opens, not only how it is spelled."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / "projects").mkdir()
    monkeypatch.setenv("HOME", str(home))
    planted = tmp_path / "jail-tmp"
    planted.mkdir()
    (planted / "x").symlink_to(home / ".ssh")
    (planted / "up").symlink_to(home)                       # CONTAINS the stores
    (planted / "fine").symlink_to(home / "projects")
    assert fsroots.never_grantable_fs(planted / "x")
    assert fsroots.never_grantable_fs(planted / "x" / "id_ed25519")
    assert fsroots.never_grantable_fs(planted / "up")
    assert not fsroots.never_grantable_fs(planted / "fine")
    assert fsroots.guarded_roots([str(planted / "x"), str(planted / "fine")]) == \
        [str(planted / "x")]
    # the jail assembler's narrower question: reached ONLY through a link
    assert fsroots.reaches_store_only_through_a_link(planted / "x")
    assert not fsroots.reaches_store_only_through_a_link(home / ".ssh")     # named openly
    assert not fsroots.reaches_store_only_through_a_link(planted / "fine")


def test_a_credential_store_that_is_itself_a_symlink_is_guarded_at_its_target(
        tmp_path, monkeypatch):
    """The other side of the same comparison: `~/.credentials` living on another volume
    behind a link is opened at the target, so the target is what may not be granted."""
    home = tmp_path / "home"
    home.mkdir()
    vault = tmp_path / "vault"
    vault.mkdir()
    (home / ".credentials").symlink_to(vault)
    monkeypatch.setenv("HOME", str(home))
    assert fsroots.never_grantable_fs(vault)
    assert fsroots.never_grantable_fs(vault / "token.json")
    assert not fsroots.never_grantable_fs(tmp_path / "elsewhere")


def test_is_resource_separates_the_classes():
    assert entities.is_resource("secret:FOO")
    assert entities.is_resource("fs-write:/tmp/x")
    assert entities.is_resource("connection:google")
    assert entities.is_resource("machine:lanbox")
    assert not entities.is_resource("action:write_util")
    assert not entities.is_resource("util:discord")
    assert not entities.is_resource("recreate:doomed")
    assert not entities.is_resource("not-an-id")


def test_normalize_grants_keeps_valid_rows_and_reports_the_rest():
    out, problems = entities.normalize_grants({
        "secret:FOO_KEY": True,           # legal true row (no native switch)
        "util:discord": False,            # legal tombstone
        "util:discord2": "yes",           # non-bool → dropped
        "bogus": False,                   # unparseable id → dropped
        "util:page-fetch": True,          # true row outside secret:* → dropped
    })
    assert out == {"secret:FOO_KEY": True, "util:discord": False}
    assert len(problems) == 3
    assert any("not an entity id" in p for p in problems)
    assert any("true (allowed) or false" in p for p in problems)
    assert any("only valid for secret:*" in p for p in problems)


def test_normalize_grants_handles_absent_and_junk():
    assert entities.normalize_grants(None) == ({}, [])
    out, problems = entities.normalize_grants(["not", "a", "mapping"])
    assert out == {} and problems and "mapping" in problems[0]


def test_every_entity_class_has_an_availability_check():
    """An id that parses is looked up in the per-class table, so a class added to the grammar
    without a check would fail the asking run's turn instead of answering it."""
    assert set(availability._CHECKS) == set(entities.CLASSES)
