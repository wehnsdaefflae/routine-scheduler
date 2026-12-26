"""A run's files over HTTP: the card that lists what the run touched, and the route behind each click.
A click is offered exactly where the route honours it: what the routine may READ, the operator may
open, judged from the live config at every call.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from web_doubles import READ_TS, run_that_read, set_roots

URL = f"/api/runs/files:{READ_TS}"


@pytest.fixture
def files(api_client, make_routine):
    """(client, tmp dir, routine dir) with the routine `files` in place."""
    client, tmp = api_client
    return client, tmp, make_routine(slug="files")


def _card(client) -> dict:
    response = client.get(f"{URL}/files")
    assert response.status_code == 200
    return response.json()


def _offered(client) -> list[bool | None]:
    return [row["servable"] for row in _card(client)["files"]]


def _fetch(client, path):
    return client.get(f"{URL}/file", params={"path": str(path)})


def test_the_rows_are_checked_together_and_keep_the_order_the_run_touched_them(files, monkeypatch):
    client, _, routine_dir = files
    paths = [routine_dir / name for name in ("z.txt", "a.txt", "middle.txt")]
    for path in paths:
        path.write_text(path.name, encoding="utf-8")
    run_dir = run_that_read(routine_dir, paths)
    history = run_dir / "history"
    history.mkdir()
    for name in ("z.md", "a.md"):
        (history / name).write_text(name, encoding="utf-8")
    (history / "directory-not-a-file").mkdir()
    rendezvous = threading.Barrier(len(paths))
    lock = threading.Lock()
    waiting = set(paths)
    original_resolve = Path.resolve

    def gated_resolve(path, *args, **kwargs):
        with lock:                                 # `within` resolves again: gate each path once
            gate = path in waiting
            waiting.discard(path)
        if gate:
            rendezvous.wait(timeout=5)             # one row at a time cannot pass this
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", gated_resolve)
    card = _card(client)
    assert not waiting
    assert card["history"] == ["a.md", "z.md"]
    assert card["files"] == [
        {"path": str(path), "reads": 1, "writes": 0, "edits": 0, "bytes": 0,
         "errors": 0, "sub": False, "bases": [""], "servable": True}
        for path in paths]


def test_a_relative_path_is_served_from_the_run_or_its_routine(files):
    """An action records its path relative to the directory it worked in; the archives of a
    compaction lie in the run's own."""
    client, _, routine_dir = files
    run_dir = run_that_read(routine_dir, ["artifacts/out.md"])
    for path, text in ((routine_dir / "artifacts" / "out.md", "# hi"),
                       (run_dir / "history" / "turn-001.md", "archived")):
        path.parent.mkdir()
        path.write_text(text, encoding="utf-8")
    assert _fetch(client, "artifacts/out.md").text == "# hi"
    assert _fetch(client, "history/turn-001.md").text == "archived"
    assert _fetch(client, "nope.md").status_code == 404


def test_a_row_is_offered_only_while_its_file_exists(files):
    """The transcript records a path, not a file: one never written or since deleted has no click,
    and gets it back with the file."""
    client, _, routine_dir = files
    run_dir = run_that_read(routine_dir, ["out.txt"])
    target = run_dir / "out.txt"
    transcript = (run_dir / "transcript.jsonl").read_bytes()
    for text in ("first bytes", "replacement"):
        assert _offered(client) == [False]
        assert _fetch(client, "out.txt").status_code == 404
        target.write_text(text, encoding="utf-8")
        assert _offered(client) == [True]
        assert _fetch(client, "out.txt").text == text
        target.unlink()
    assert (run_dir / "transcript.jsonl").read_bytes() == transcript


def test_a_read_grant_opens_its_tree_and_no_other_and_only_while_it_holds(files):
    """Whatever the run may read, the operator may open. The grant is read at every call, so
    revoking it closes the tree at once."""
    client, tmp, routine_dir = files
    sources = [tmp / tree / "source.txt" for tree in ("granted", "ungranted")]
    for source in sources:
        source.parent.mkdir()
        source.write_text(f"{source.parent.name} bytes", encoding="utf-8")
    run_that_read(routine_dir, sources)
    for reads, offered in (([], [False, False]), ([tmp / "granted"], [True, False]),
                           ([], [False, False])):
        set_roots(routine_dir, reads=reads)
        assert _offered(client) == offered
        answers = [_fetch(client, source) for source in sources]
        assert [a.status_code for a in answers] == [200 if o else 400 for o in offered]
        assert [a.text for a, o in zip(answers, offered, strict=True) if o] == (
            ["granted bytes"] if reads else [])
        assert not [a for a, o in zip(answers, offered, strict=True)
                    if not o and "granted bytes" in a.text]
    assert "outside all of them" in answers[1].json()["detail"]      # the boundary is named


def test_a_link_is_judged_by_where_it_points_now(files):
    """A link outside every root that leads into a grant is served; retargeted, it is refused on
    the next call, and nothing says where it leads."""
    client, tmp, routine_dir = files
    allowed, denied = tmp / "granted" / "source.txt", tmp / "private-target.txt"
    allowed.parent.mkdir()
    allowed.write_text("allowed bytes", encoding="utf-8")
    denied.write_text("PRIVATE BYTES", encoding="utf-8")
    alias = tmp / "outside-all-roots-link"
    run_that_read(routine_dir, [alias])
    set_roots(routine_dir, reads=[allowed.parent])
    for target, served in ((allowed, True), (denied, False), (allowed, True)):
        alias.unlink(missing_ok=True)
        alias.symlink_to(target)
        assert _offered(client) == [served]
        answer = _fetch(client, alias)
        if served:
            assert answer.text == "allowed bytes"
        else:
            assert answer.status_code == 400
            told = answer.text + json.dumps(_card(client))
            assert "PRIVATE BYTES" not in told and str(denied) not in told


def test_denied_write_only_broken_and_directory_rows_offer_nothing(files):
    client, tmp, routine_dir = files
    secret, written = tmp / "private" / "secret.txt", tmp / "write-only" / "written.txt"
    for path in (secret, written):
        path.parent.mkdir()
        path.write_text("PRIVATE BYTES", encoding="utf-8")
    escape, broken, directory = (routine_dir / name for name in ("escape", "broken", "a-directory"))
    escape.symlink_to(secret)
    broken.symlink_to(secret.parent / "missing.txt")
    directory.mkdir()
    paths = [escape, broken, directory, written]
    run_that_read(routine_dir, paths)
    set_roots(routine_dir, writes=[written.parent])      # a write root is not a read root
    card = _card(client)
    assert [row["path"] for row in card["files"]] == [str(path) for path in paths]
    assert _offered(client) == [False] * len(paths)
    assert str(secret.parent) not in json.dumps(card)    # only the recorded paths are exposed
    for path in paths:
        response = _fetch(client, path)
        assert response.status_code == 400
        assert "PRIVATE BYTES" not in response.text


def test_a_child_runs_row_resolves_in_the_childs_directory(files):
    """A child works under `sub/<n>`: resolved against its parent alone, its rows would offer
    links that 404."""
    client, _, routine_dir = files
    child = run_that_read(routine_dir, []) / "sub" / "1"
    (child / "build").mkdir(parents=True)
    (child / "build" / "out.txt").write_text("child bytes", encoding="utf-8")
    (child / "transcript.jsonl").write_text(json.dumps({
        "type": "observation", "turn": 1,
        "payload": {"kind": "write_file", "path": "build/out.txt", "bytes": 11}}) + "\n",
        encoding="utf-8")
    assert _card(client)["files"] == [
        {"path": "build/out.txt", "reads": 0, "writes": 1, "edits": 0, "bytes": 11, "errors": 0,
         "sub": True, "bases": ["sub/1"], "servable": True}]
    assert _fetch(client, "build/out.txt").text == "child bytes"


def test_an_empty_card_checks_nothing_and_an_unknown_run_keeps_its_error(files, monkeypatch):
    client, _, routine_dir = files
    run_that_read(routine_dir, [])

    def unexpected(*_args, **_kwargs):
        raise AssertionError("no row, and a row check was submitted")

    monkeypatch.setattr(client.app.state.file_checks._pool, "submit", unexpected)
    assert _card(client) == {"files": [], "history": [], "pending": False}
    assert client.get("/api/runs/not-a-run/files").status_code == 400
    assert client.get("/api/runs/files:20990101-000000/files").status_code == 404
