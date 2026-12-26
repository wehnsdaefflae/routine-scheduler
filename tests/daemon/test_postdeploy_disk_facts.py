"""What the deploy checklist reads off the disk: the version of the checkout, the homes the daemon
writes, and every file in them owned by another uid than the homes' owner.
"""

import pytest

from rsched.daemon import postdeploy_probe


def test_the_walk_finds_a_file_owned_by_another_uid_inside_a_clean_home(tmp_path):
    """The home's own directory is fine and one file inside it is not. The reference uid is faked
    past the real one, since a test cannot chown to root."""
    home = tmp_path / "routines"
    (home / "sub").mkdir(parents=True)
    (home / "sub" / "auth.json").write_text("{}", encoding="utf-8")

    stats, truncated = postdeploy_probe.owner_stats([home], reference=-999)

    assert not truncated
    assert str(home / "sub" / "auth.json") in [s.path for s in stats]
    assert all(s.exists for s in stats)


def test_the_walk_reports_a_home_that_is_absent_rather_than_claiming_an_owner(tmp_path):
    stats, _ = postdeploy_probe.owner_stats([tmp_path / "never-created"], reference=0)

    assert len(stats) == 1
    assert not stats[0].exists and stats[0].uid == -1


def test_a_walk_that_hits_its_file_cap_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(postdeploy_probe, "WALK_FILE_CAP", 2)
    home = tmp_path / "routines"
    home.mkdir()
    for i in range(5):
        (home / f"f{i}").write_text("x", encoding="utf-8")

    _stats, truncated = postdeploy_probe.owner_stats([home], reference=-999)

    assert truncated


def test_the_reference_uid_is_the_homes_owner_and_not_whoever_ran_the_command(cli_server):
    """Run as root inside the container, every root-owned file would compare equal to `os.getuid()`
    and the check would pass on the very instance it exists to catch."""
    assert postdeploy_probe.daemon_uid(cli_server) == cli_server.routines_home.stat().st_uid


def test_the_checkout_version_is_read_as_text_from_the_tree_that_was_deployed(tmp_path):
    pkg = tmp_path / "src" / "rsched"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('"""doc"""\n__version__ = "0.444.0"\n', encoding="utf-8")

    assert postdeploy_probe.checkout_version(tmp_path) == "0.444.0"


@pytest.mark.parametrize("repo", [None, "missing"])
def test_an_unreadable_checkout_version_is_empty_and_never_raises(tmp_path, repo):
    target = None if repo is None else tmp_path / repo
    assert postdeploy_probe.checkout_version(target) == ""


def test_the_homes_checked_are_the_ones_the_daemon_writes(cli_server):
    homes = [str(h) for h in postdeploy_probe.daemon_homes(cli_server)]

    assert str(cli_server.routines_home) in homes
    assert str(cli_server.libraries_home) in homes
    assert len(homes) == len(set(homes))
