"""The git remotes the Settings page is given: probed before use, and set as the address the
scheduler's own code is pushed to. An address is never read as an option of git.
"""

from __future__ import annotations

import pytest
import yaml

from git_util_repos import clone_of, git, make_origin, make_repo

SOURCE, PROBE = "/api/settings/source", "/api/settings/test-remote"


@pytest.fixture
def instance(api_client, tmp_path):
    """(client, the scheduler's own repo, which has no origin yet)."""
    client, _ = api_client
    source = make_repo(tmp_path / "src_repo")
    client.app.state.server.source_repo = source
    return client, source


def _bare(path):
    path.mkdir()
    git(path, "init", "-q", "--bare")
    return path


def test_the_probe_reaches_a_remote_or_says_why_not(api_client, tmp_path):
    client, _ = api_client
    origin, _clone = make_origin(tmp_path)
    reached = client.post(PROBE, json={"remote": str(origin)}).json()
    assert (reached["ok"], reached["branches"]) == (True, 1)
    for remote in ("", str(tmp_path / "nope.git")):
        missed = client.post(PROBE, json={"remote": remote}).json()
        assert missed["ok"] is False and missed["error"]


def test_a_probed_address_is_never_an_option_of_git(api_client, tmp_path, monkeypatch):
    """Read as one, `--upload-pack=<command>` would run that command against whatever repository
    the daemon was started in, and any other flag would report that one's origin as reached."""
    client, _ = api_client
    origin, _clone = make_origin(tmp_path)
    monkeypatch.chdir(clone_of(origin, tmp_path / "started-in"))
    ran = tmp_path / "ran"
    for remote in (f"--upload-pack=touch {ran};", "--quiet"):
        assert client.post(PROBE, json={"remote": remote}).json()["ok"] is False
    assert not ran.exists()


def test_the_source_remote_is_saved_and_the_branch_pushed_there(instance, tmp_path):
    client, source = instance
    fork = _bare(tmp_path / "fork.git")
    before = client.get(SOURCE).json()
    assert before == {"home": str(source), "exists": True, "branch": "main", "remote": ""}
    saved = client.put(SOURCE, json={"remote": str(fork)}).json()
    assert (saved["ok"], saved["pushed"]) == (True, True)
    assert git(fork, "rev-parse", "main") == git(source, "rev-parse", "HEAD")
    assert yaml.safe_load((tmp_path / "config.yaml").read_text())["source_remote"] == str(fork)
    assert client.get(SOURCE).json()["remote"] == str(fork)


@pytest.mark.parametrize("had_origin", [False, True])
def test_a_source_address_with_a_dash_becomes_the_origin_all_the_same(instance, tmp_path,
                                                                     had_origin):
    """Read as an option the command fails, the old address stays, and the push goes there while
    the page reports the new one."""
    client, source = instance
    old = _bare(tmp_path / "old.git")
    if had_origin:
        git(source, "remote", "add", "origin", str(old))
    assert client.put(SOURCE, json={"remote": "--push"}).json()["pushed"] is False
    assert git(source, "config", "remote.origin.url") == "--push"
    assert git(old, "for-each-ref") == ""
