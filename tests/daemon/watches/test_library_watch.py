"""The library watch: a change that arrives as a commit, past every write gate, is read once per new
HEAD. What it breaks for a routine becomes one decision, withdrawn when the gap closes; a document
nothing can parse becomes one health event; and nothing it meets reaches the tick.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from helpers import util_src
from library_world import break_sig, build_world, library_git
from rsched.daemon.watches import cadence, library
from rsched.daemon.watches import library_git as head_reads
from rsched.daemon.watches.library import LibraryWatch
from rsched.git import libgit
from rsched.messages import pending


@pytest.fixture
def world(tmp_path, monkeypatch):
    return build_world(tmp_path, monkeypatch)


def test_first_boot_records_head_without_reporting(world):
    """A fresh install must not announce its whole library as drift."""
    server, _lib, routines = world
    LibraryWatch(server).check()
    assert pending.load_all(routines) == []
    assert (routines / ".control" / "library-head.json").is_file()


def test_a_commit_that_breaks_a_holder_queues_a_decision(world):
    """A break is a decision, expose the secret or unbind, which the Decisions page settles."""
    server, lib, routines = world
    watch = LibraryWatch(server)
    watch.check()                                   # baseline

    break_sig(lib)
    watch.check()

    recs = pending.load_all(routines)
    assert len(recs) == 1
    rec = recs[0]
    assert rec["kind"] == "library-drift" and rec["routine"] == "holder"
    assert "NEW_PIN" in rec["summary"] and "sig: require a PIN" in rec["summary"]
    assert rec["fields"]["entity"] == "holder:secret:NEW_PIN"


def test_the_same_gap_is_queued_once_not_once_per_commit(world):
    server, lib, routines = world
    watch = LibraryWatch(server)
    watch.check()
    break_sig(lib)
    watch.check()
    (lib / "utils" / "sig" / "main.py").write_text(
        util_src("sig", secrets="NEW_PIN") + "# unrelated\n", encoding="utf-8")
    library_git(lib, "add", "-A")
    library_git(lib, "commit", "-qm", "two")
    watch.check()
    assert len(pending.load_all(routines)) == 1


def test_a_library_change_that_closes_the_gap_withdraws_its_record(world):
    """A record whose gap is closed asks for a decision nobody needs to make any more."""
    server, lib, routines = world
    watch = LibraryWatch(server)
    watch.check()
    break_sig(lib)
    watch.check()
    assert len(pending.load_all(routines)) == 1
    (lib / "utils" / "sig" / "main.py").write_text(util_src("sig"), encoding="utf-8")
    library_git(lib, "add", "-A")
    library_git(lib, "commit", "-qm", "sig: the PIN is optional again")
    watch.check()
    assert pending.load_all(routines) == []


def test_a_gap_closed_with_the_library_standing_still_is_withdrawn_at_the_next_start(
        world, monkeypatch):
    """The secret is added to the store: nothing in the library moved, so only the sweep a
    new process makes at its first check can see the record is moot."""
    server, lib, routines = world
    watch = LibraryWatch(server)
    watch.check()
    break_sig(lib)
    watch.check()
    (routines / "archived").mkdir()                   # a record for a routine that is gone…
    pending.queue(server, kind="library-drift", routine="archived", run_id="",
                  fields={"entity": "archived:secret:X", "node": {}, "head": ""}, summary="s")
    assert len(pending.load_all(routines)) == 2
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda *a, **k: {"NEW_PIN": "1234"})
    LibraryWatch(server).check()                     # a new process, the same HEAD
    assert pending.load_all(routines) == []           # …goes with it


def test_a_gap_that_is_still_open_keeps_its_record_through_the_sweep(world):
    server, lib, routines = world
    watch = LibraryWatch(server)
    watch.check()
    break_sig(lib)
    watch.check()
    LibraryWatch(server).check()
    assert [r["fields"]["entity"] for r in pending.load_all(routines)] == ["holder:secret:NEW_PIN"]


def test_an_unchanged_head_does_no_work(world):
    server, _lib, routines = world
    watch = LibraryWatch(server)
    watch.check()
    watch.check()
    assert pending.load_all(routines) == []


def test_git_reads_go_through_the_one_invoker(world, monkeypatch):
    """`libgit.git` alone holds the timeout, the kill and the check every git call owes."""
    server, _lib, _routines = world
    seen: list[tuple] = []
    real = libgit.git

    def spy(home, *args, **kw):
        seen.append(args)
        return real(home, *args, **kw)

    monkeypatch.setattr(libgit, "git", spy)
    LibraryWatch(server).check()
    assert seen[0] == ("rev-parse", "HEAD")
    assert any(a[:2] == ("log", "-1") for a in seen)


def test_a_missing_git_repo_never_reaches_the_tick_guard(world, monkeypatch):
    """`libgit.git` raises for a missing repository or binary; both are ordinary states here."""
    server, _lib, _routines = world

    def boom(home, *args, **kw):
        raise OSError("git is not installed")

    monkeypatch.setattr(libgit, "git", boom)
    LibraryWatch(server).check()          # no raise: an empty head is "nothing to compare"


def test_a_non_git_library_is_a_no_op(tmp_path, monkeypatch):
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    lib, routines = tmp_path / "lib", tmp_path / "routines"
    lib.mkdir()
    routines.mkdir()
    server = SimpleNamespace(libraries_home=lib, permissions_home=lib / "permissions",
                             rules_home=lib / "rules", routines_home=routines, machines={})
    LibraryWatch(server).check()
    assert not (routines / ".control" / "library-head.json").exists()


def test_only_blocking_rows_queue(world):
    """An interrupt asks the user at the moment it matters; queued too, it would bury the signal."""
    server, lib, routines = world
    watch = LibraryWatch(server)
    watch.check()
    (lib / "rules" / "status-page.md").write_text(
        "---\ntags: [a, b, c]\nexpects:\n  fs-write: ['*']\n---\n# rule: status page — x\n",
        encoding="utf-8")
    (routines / "holder" / "routine.yaml").write_text(yaml.safe_dump(
        {"description": "t", "permissions": [], "rules": ["status-page"],
         "capabilities": {"utils": []}}), encoding="utf-8")
    library_git(lib, "add", "-A")
    library_git(lib, "commit", "-qm", "status-page expects a root")
    watch.check()
    assert pending.load_all(routines) == []          # the expects: row is an interrupt


async def test_head_is_read_on_its_own_interval_not_once_per_tick(world, monkeypatch):
    """A `rev-parse` is a fork, and the scheduler ticks every few seconds; the boot check runs at
    once."""
    server, _lib, _routines = world
    reads: list[str] = []
    real_head = head_reads.head
    monkeypatch.setattr(head_reads, "head",
                        lambda repo: reads.append(str(repo)) or real_head(repo))
    watch = LibraryWatch(server)
    await watch.tick()                       # boot: read
    await watch.tick()                       # immediately after: skipped
    assert len(reads) == 1
    later = cadence.monotonic() + library.CHECK_EVERY_S + 1
    monkeypatch.setattr(cadence, "monotonic", lambda: later)
    await watch.tick()
    assert len(reads) == 2


def _health(routines: Path) -> list[dict]:
    path = routines / ".control" / "health-events.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _break_converse(lib: Path, routines: Path) -> None:
    """A pattern whose import list holds prose, so it no longer parses; committed, because the
    watch looks only when HEAD moves."""
    wdir = lib / "workflows"
    wdir.mkdir(exist_ok=True)
    (wdir / "converse.py").write_text(
        "from routine.actions import (read_file, sequential child run, finish)\n"
        'META = {"name": "Converse", "slug": "converse"}\n', encoding="utf-8")
    library_git(lib, "add", "-A")
    library_git(lib, "commit", "-qm", "the migration rewrote prose into an import list")


def test_a_library_pattern_that_stopped_parsing_reaches_the_health_stream(world):
    """Every conversation is made from `converse.py`, and the boot seeder restores only a MISSING
    document, never a corrupted one: nothing else would say why creating one fails."""
    server, lib, routines = world
    watch = LibraryWatch(server)
    watch.check()                                   # first boot: record HEAD
    _break_converse(lib, routines)
    watch.check()
    rows = [r for r in _health(routines) if r["event"] == "library_doc_unreadable"]
    assert len(rows) == 1, _health(routines)
    assert "converse.py" in rows[0]["detail"] and rows[0]["docs"] == 1
    assert rows[0]["routine"] == "(library)"         # the damage is nobody's and everybody's


def test_the_same_breakage_is_not_refiled_at_every_restart(world):
    """The latch is on disk: one kept in memory would file the standing condition again at every
    start."""
    server, lib, routines = world
    LibraryWatch(server).check()
    _break_converse(lib, routines)
    LibraryWatch(server).check()
    for _ in range(3):                                # three restarts, same broken HEAD
        LibraryWatch(server).check()
    rows = [r for r in _health(routines) if r["event"] == "library_doc_unreadable"]
    assert len(rows) == 1, [r["detail"] for r in rows]


def test_a_doc_with_only_style_problems_is_not_reported(world):
    """Only a document nothing can READ is a fleet condition; the linter reports far more."""
    server, lib, routines = world
    LibraryWatch(server).check()
    wdir = lib / "workflows"
    wdir.mkdir(exist_ok=True)
    # parses, but its slug does not match its filename and META is incomplete
    (wdir / "tidy.py").write_text('META = {"name": "T", "slug": "other"}\n', encoding="utf-8")
    library_git(lib, "add", "-A")
    library_git(lib, "commit", "-qm", "a pattern with style problems only")
    LibraryWatch(server).check()
    assert [r for r in _health(routines) if r["event"] == "library_doc_unreadable"] == []
