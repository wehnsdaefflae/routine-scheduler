"""No test reaches the LIVE instance: every write into its homes and every spawn of this package's
CLI is refused (tests/support/production_guard.py), and what a test resolves by default — the
config, the secrets, the docs, the state home — is under its own tmp dir (`_hermetic_home`)."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import production_guard as guard
from helpers import server_for
from rsched.connections.store import connections_path
from rsched.core.paths import atomic_write, config_file, expand
from rsched.readmodels.stats.util_calls import snapshot_path, write_util_stats_snapshot
from rsched.secrets.store import scoped_path, secrets_path
from rsched.web.system.guides import docs_out_dir
from run_builders import git_in
from scripted_endpoint import finish
from scripted_run import probe, run_scripted

#: The config and the state dir this process resolves with no fixture in the way — read at
#: IMPORT, before `_hermetic_home` redirects them.
REAL_CONFIG = config_file()
REAL_STATE_DIR = Path(os.environ.get("XDG_STATE_HOME")
                      or expand("~/.local/state")) / "routine-scheduler"


@pytest.fixture
def protected(tmp_path, monkeypatch):
    """Re-point the barrier at a tmp dir standing in for a live instance home."""
    home = tmp_path / "pretend-instance"
    home.mkdir()
    (home / "config.yaml").write_bytes(b"ok\n")   # seeded BEFORE the barrier covers the dir
    monkeypatch.setattr(guard, "_EXACT", frozenset({str(home)}))
    monkeypatch.setattr(guard, "_PREFIXES", (f"{home}{os.sep}",))
    return home


def test_open_for_writing_inside_a_protected_home_is_refused(protected):
    # the builtin `open`, deliberately: the barrier patches it and `io.open` separately
    with pytest.raises(guard.ProductionWriteError) as exc, \
            open(protected / "reports.jsonl", "a", encoding="utf-8") as fh:  # noqa: PTH123
        fh.write("{}\n")
    assert str(protected) in str(exc.value)
    assert not (protected / "reports.jsonl").exists()


def test_the_sessions_own_temp_tree_is_writable_even_inside_a_protected_home(tmp_path,
                                                                             monkeypatch):
    """A run's commands are given a scratch folder under the routines home and no `/tmp`, so the
    suite's own temp tree can lie INSIDE a protected home: what the barrier exists to refuse is a
    test reaching the live instance's data, never a test writing in the directory pytest handed
    it. Without this the session's own basetemp is refused and every `tmp_path` test dies in its
    setup. The home and the scratch folder are made before the barrier covers them, as the engine
    makes them before a run's first command."""
    home = tmp_path / "pretend-instance"
    tmpdir = home / ".scratch" / "54c154907120"          # what TMPDIR names inside a run
    tmpdir.mkdir(parents=True)
    monkeypatch.setattr(guard, "_EXACT", frozenset({str(home)}))
    monkeypatch.setattr(guard, "_PREFIXES", (f"{home}{os.sep}",))
    monkeypatch.setattr(guard, "_TEMP_ROOTS", (*guard._TEMP_ROOTS, str(tmpdir)))

    basetemp = tmpdir / "pytest-of-mark" / "pytest-1"
    basetemp.mkdir(parents=True)
    (basetemp / "scratch.txt").write_text("ok", encoding="utf-8")

    assert (basetemp / "scratch.txt").read_text(encoding="utf-8") == "ok"
    with pytest.raises(guard.ProductionWriteError):
        (home / "reports.jsonl").write_text("{}\n", encoding="utf-8")


def test_reading_is_untouched(protected):
    assert Path(protected / "config.yaml").read_bytes() == b"ok\n"


def test_atomic_write_is_covered(protected):
    """paths.atomic_write never calls open() on its target — it mkstemps beside it and
    renames. Both halves land inside the home, and both are refused.
    """
    with pytest.raises(guard.ProductionWriteError):
        atomic_write(protected / "status.json", "{}")
    assert [p.name for p in protected.iterdir()] == ["config.yaml"]  # no temp file survived


def test_mkdir_and_unlink_are_covered(protected):
    with pytest.raises(guard.ProductionWriteError):
        (protected / "new-routine").mkdir()
    with pytest.raises(guard.ProductionWriteError):
        (protected / "config.yaml").unlink()


def test_writes_outside_a_protected_home_pass(protected, tmp_path):
    atomic_write(tmp_path / "fine.json", "{}")
    assert (tmp_path / "fine.json").read_text(encoding="utf-8") == "{}"


def test_rmtree_cannot_empty_a_protected_home(tmp_path, monkeypatch):
    """`shutil.rmtree` deletes through `unlink(name, dir_fd=…)` and `rmdir(name, dir_fd=…)`.
    Read against the cwd every bare name looks harmless, and only the final `rmdir`, the one
    call made with a full path, would be refused — after the home was already empty.
    """
    home = tmp_path / "pretend-instance"
    (home / "runs" / "r1").mkdir(parents=True)
    (home / "runs" / "r1" / "status.json").write_bytes(b"{}")
    monkeypatch.setattr(guard, "_EXACT", frozenset({str(home)}))
    monkeypatch.setattr(guard, "_PREFIXES", (f"{home}{os.sep}",))
    with pytest.raises(guard.ProductionWriteError):
        shutil.rmtree(home / "runs")
    assert (home / "runs" / "r1" / "status.json").read_bytes() == b"{}"


def test_a_dotdot_cannot_walk_a_write_into_a_protected_home(protected, tmp_path):
    """The prefix check is lexical, so the path is normalised first: `<tmp>/x/../<home>/…`
    starts with no protected prefix, and the kernel resolves it into the home all the same.
    """
    (tmp_path / "elsewhere").mkdir()
    sneaky = tmp_path / "elsewhere" / ".." / protected.name / "reports.jsonl"
    with pytest.raises(guard.ProductionWriteError):
        sneaky.write_text("{}\n", encoding="utf-8")
    assert not (protected / "reports.jsonl").exists()


def test_a_relative_symlink_into_a_protected_home_is_refused(protected, tmp_path):
    """A link into a home is a write route the string check cannot see through later, so
    making one is refused — and a RELATIVE target resolves against the link's own directory,
    never the cwd.
    """
    (tmp_path / "sub").mkdir()
    with pytest.raises(guard.ProductionWriteError):
        (tmp_path / "sub" / "link").symlink_to(Path("..") / protected.name)
    assert not (tmp_path / "sub" / "link").is_symlink()


def test_the_protected_set_is_derived_and_covers_the_real_instance(monkeypatch):
    """Not an inline list: the paths come from registry.all_homes, so a home added to the system
    is covered. The set is computed at IMPORT, before any fixture redirects `~`, so it names the
    real instance; recomputed here with the redirect undone, every real home is in it.
    """
    from rsched.config import load_server_config
    from rsched.runs.registry import all_homes

    monkeypatch.setattr("rsched.config.lenient.expand", expand)     # undo the hermetic `~`
    monkeypatch.setattr("rsched.config.server.expand", expand)
    real, _ = load_server_config(REAL_CONFIG)
    homes = {*all_homes(real), real.libraries_home, REAL_CONFIG.parent}
    assert all(len(Path(p).parts) > 2 for p in guard._EXACT)  # never a root-ish path
    assert {str(h) for h in homes if len(h.parts) > 2} <= guard._EXACT
    assert str(REAL_STATE_DIR) in guard._EXACT


def test_a_write_to_the_real_state_home_is_refused(monkeypatch):
    """A test that resolves the real snapshot path without the redirect is stopped, not
    believed: writing it would replace the statistics the console shows."""
    monkeypatch.setenv("XDG_STATE_HOME", str(REAL_STATE_DIR.parent))
    assert snapshot_path().parent == REAL_STATE_DIR
    with pytest.raises(guard.ProductionWriteError):
        snapshot_path().write_text("{}", encoding="utf-8")


@pytest.mark.parametrize("resolve", [
    config_file, secrets_path, lambda: scoped_path("x"), connections_path, docs_out_dir,
    snapshot_path,
], ids=["config", "secrets", "scoped-secrets", "connections", "docs", "state-home"])
def test_every_default_path_resolves_under_the_tests_own_dir(tmp_path, resolve):
    """The secret stores, the OAuth connections and the push keys follow the config FILE; the
    generated docs and the state home follow neither it nor the patched `expand`, and each has a
    variable of its own."""
    assert tmp_path in resolve().parents


def test_a_spawned_interpreter_is_redirected_too(tmp_path):
    """The redirects are environment variables because the engine's gate and every util run in a
    child, where no monkeypatch reaches."""
    child = subprocess.run(
        [sys.executable, "-c",
         ("from rsched.core.paths import config_file\n"
         "from rsched.readmodels.stats.util_calls import snapshot_path\n"
         "print(config_file(), snapshot_path(), sep='\\n')")],
        capture_output=True, text=True, timeout=60, check=True)
    paths = [Path(line) for line in child.stdout.splitlines()]
    assert len(paths) == 2
    assert [p for p in paths if tmp_path not in p.parents] == []


def test_a_finished_engine_run_writes_its_statistics_to_the_hermetic_state_home(
        make_routine, scripted):
    """A complete run and the snapshot written after it, end to end: the real state dir is not
    touched, and the file lands where the redirect points."""
    before = REAL_STATE_DIR.stat().st_mtime_ns if REAL_STATE_DIR.is_dir() else None
    d, _ep, status, _run_dir, _events = run_scripted(make_routine, scripted, [probe(), finish()])
    assert status == "ok"
    assert isinstance(write_util_stats_snapshot(server_for(d)), dict)
    assert snapshot_path().is_file()
    after = REAL_STATE_DIR.stat().st_mtime_ns if REAL_STATE_DIR.is_dir() else None
    assert after == before


@pytest.mark.parametrize("argv", [
    ["rsched", "engine-run", "x"],
    ["/opt/venv/bin/rsched", "daemon"],
    ["/usr/bin/python3", "-P", "-m", "rsched.cli", "engine-run", "x"],
    ["/usr/bin/python3", "-m", "rsched", "abort", "x"],
    "python -m rsched.cli engine-run x",
    # the documented spellings: a launcher resolves the console script, so argv[0] is not rsched
    ["uv", "run", "rsched", "daemon"],
    "uv run rsched run-once x",
    ["uvx", "rsched", "validate"],
    ["env", "RSCHED_BIND=0.0.0.0", "rsched", "daemon"],
])
def test_spawning_this_packages_cli_is_refused(argv):
    """Any subcommand, any spelling: that child is a fresh interpreter that would load the
    production config.
    """
    with pytest.raises(guard.ProductionWriteError) as exc:
        guard._refuse_cli(argv)
    assert "PRODUCTION" in str(exc.value)


@pytest.mark.parametrize("argv", [
    ["bash", "-c", "sleep 0.2"],
    ["uv", "run", "--script", "main.py"],
    ["uv", "run", "--script", "main.py", "rsched"],   # a util handed the word as an argument
    ["python3", "-c", "print('rsched')"],
    ["git", "-C", "/srv/checkout", "commit"],
])
def test_the_spawns_tests_really_make_are_left_alone(argv):
    guard._refuse_cli(argv)   # no raise: stub engines, utils, git


async def test_the_barrier_reaches_asyncio_spawns():
    """The daemon's Runner spawns through asyncio, not `subprocess.Popen`."""
    with pytest.raises(guard.ProductionWriteError):
        await asyncio.create_subprocess_exec("python3", "-m", "rsched.cli", "engine-run", "x")
    proc = await asyncio.create_subprocess_exec("bash", "-c", "true")
    await proc.wait()


# ---- a commit only in a repository of the test's own -------------------------------------------


@pytest.fixture
def around(tmp_path, monkeypatch):
    """A repository AROUND the suite's temp dir — a checkout whose worktree holds it — and a
    test's directory in that temp dir."""
    outer = tmp_path / "checkout"
    inside = outer / "tmp" / "test_x0"
    inside.mkdir(parents=True)
    git_in(outer, "init", "-q", "-b", "main")
    monkeypatch.setattr(guard, "_TEMP_ROOTS", (str(outer / "tmp"),))
    return outer, inside


def test_a_commit_into_the_repository_around_the_temp_dir_is_refused(around):
    outer, inside = around
    with pytest.raises(guard.ProductionWriteError, match="repository around"):
        git_in(inside, "commit", "--allow-empty", "-qm", "x")
    with pytest.raises(guard.ProductionWriteError, match=str(outer)):
        subprocess.run(["git", "commit", "--allow-empty", "-qm", "x"], cwd=inside, check=False)
    assert git_in(inside, "log", check=False).returncode != 0      # reading stays allowed


def test_a_commit_in_a_repository_of_the_tests_own_passes(around):
    _outer, inside = around
    git_in(inside, "init", "-q", "-b", "main")
    (inside / "sub").mkdir()
    git_in(inside / "sub", "commit", "--allow-empty", "-qm", "x")
    assert git_in(inside, "log", "--format=%s").stdout == "x\n"


def test_a_write_before_any_redirection_names_the_fixtures_scope(protected, monkeypatch):
    """A fixture wider than one test runs before `_hermetic_home`, so its config is the real one:
    the refusal says that, or its reader looks in the test for a fault the fixture has."""
    with pytest.raises(guard.ProductionWriteError) as exc:
        (protected / "x").write_text("", encoding="utf-8")
    assert "scope" not in str(exc.value)
    monkeypatch.setattr(guard, "_SESSION_CONFIG", os.environ["RSCHED_CONFIG"])
    with pytest.raises(guard.ProductionWriteError, match="session- or module-scoped fixture"):
        (protected / "x").write_text("", encoding="utf-8")
