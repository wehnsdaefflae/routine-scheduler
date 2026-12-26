"""`/api/fs/list`, the console's directory picker on the server's filesystem: what it lists, how it
says that it could not look, and the one place it never shows.
"""

from __future__ import annotations

import errno
from pathlib import Path

import pytest

from rsched.web.system import fs


@pytest.fixture
def listing(api_client):
    """(a function from a path to the route's answer, the tmp dir)."""
    client, tmp = api_client
    return lambda path=None: client.get("/api/fs/list", params={"path": str(path)} if path else {}
                                        ), tmp


def test_directories_come_first_and_the_parent_is_named(listing):
    ask, tmp = listing
    base = tmp / "browse"
    for name in ("beta", "alpha"):
        (base / name).mkdir(parents=True)
    for name in ("zfile.md", "afile.txt"):
        (base / name).write_text("x", encoding="utf-8")
    body = ask(base).json()
    assert (body["path"], body["parent"], body["truncated"]) == (str(base), str(tmp), False)
    assert [(e["name"], e["is_dir"]) for e in body["entries"]] == [
        ("alpha", True), ("beta", True), ("afile.txt", False), ("zfile.md", False)]


def test_no_path_and_a_tilde_are_the_home_directory(listing, monkeypatch):
    ask, tmp = listing
    monkeypatch.setenv("HOME", str(tmp))
    assert ask().json()["path"] == ask("~").json()["path"] == str(tmp)


def test_the_filesystem_root_has_no_parent(listing, monkeypatch):
    """The listing itself is stood in for: inside a jail `/` cannot be read."""
    ask, tmp = listing
    real = Path.iterdir
    monkeypatch.setattr(Path, "iterdir", lambda self: real(tmp if self == Path("/") else self))
    assert ask("/").json()["parent"] is None


def test_a_path_that_is_no_directory_says_what_is_wrong_with_it(listing):
    """A symlink loop and an embedded NUL raise from `resolve`, each its own kind of error."""
    ask, tmp = listing
    (tmp / "afile").write_text("x", encoding="utf-8")
    (tmp / "loop").symlink_to(tmp / "loop")
    assert ask(tmp / "nope").status_code == 404
    assert ask(tmp / "afile").status_code == 400
    for path in (tmp / "loop", f"{tmp}/a\x00b"):
        r = ask(path)
        assert r.status_code == 400 and r.json()["detail"].startswith("bad path"), r.text


def test_a_dead_mount_is_a_marked_directory_and_an_error_once_entered(listing, monkeypatch):
    """Demoted to a file or left out, it would read as "the directory is empty"; entered, every
    stat on it raises, which must not read as a crash of the console."""
    ask, tmp = listing
    dead = tmp / "mnt" / "share"
    dead.mkdir(parents=True)
    (tmp / "mnt" / "ok").mkdir()

    def raising(name):
        real = getattr(Path, name)

        def call(self, *args, **kwargs):
            if self == dead:
                raise OSError(errno.ENOTCONN, "Transport endpoint is not connected", str(self))
            return real(self, *args, **kwargs)

        return call

    for name in ("stat", "iterdir", "is_dir"):
        monkeypatch.setattr(Path, name, raising(name))
    entries = {e["name"]: e for e in ask(dead.parent).json()["entries"]}
    assert entries["share"]["is_dir"] is entries["share"]["unreadable"] is True
    assert entries["ok"]["is_dir"] is True and "unreadable" not in entries["ok"]
    r = ask(dead)
    assert r.status_code == 502 and "not connected" in r.json()["detail"]


def test_a_huge_directory_is_cut_and_says_so(listing, monkeypatch):
    ask, tmp = listing
    monkeypatch.setattr(fs, "MAX_ENTRIES", 3)
    (tmp / "many").mkdir()
    for n in range(5):
        (tmp / "many" / f"f{n}.txt").write_text("x", encoding="utf-8")
    body = ask(tmp / "many").json()
    assert body["truncated"] is True and len(body["entries"]) == 3


def test_the_credential_stores_are_not_browsable(listing, monkeypatch):
    """The sandbox keeps their very names from a run. This is no tier refusal: with that marker the
    console would drop a good token and ask for another."""
    ask, tmp = listing
    config = tmp / "config-home"
    (config / ".mounts").mkdir(parents=True)
    monkeypatch.setattr("rsched.core.paths.config_file", lambda: config / "config.yaml")
    for path in (config, config / ".mounts"):
        r = ask(path)
        assert r.status_code == 403 and "credentials" in r.json()["detail"]
        assert "www-authenticate" not in r.headers
