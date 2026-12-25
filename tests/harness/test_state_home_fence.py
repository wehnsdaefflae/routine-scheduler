"""The suite must not rewrite the operator's util-stats snapshot (F684)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import production_guard as guard
from rsched.core.paths import expand
from rsched.readmodels.stats.util_calls import snapshot_path, write_util_stats_snapshot

#: The REAL snapshot, resolved the way the production code does but with the environment the
#: host actually has — read at import, before `_hermetic_home` redirects the variable.
REAL_STATE_DIR = Path(expand("~/.local/state")) / "routine-scheduler"


def test_the_state_home_is_hermetic_in_process(tmp_path):
    """The fence itself: the snapshot a test writes lands under its own tmp dir."""
    assert tmp_path in snapshot_path().parents, snapshot_path()
    assert REAL_STATE_DIR not in snapshot_path().parents


def test_the_state_home_is_hermetic_in_a_child_too(tmp_path):
    """An environment variable rather than a monkeypatch, because the engine's gate
    preparation and every util run in a SPAWNED interpreter, where no patch reaches — the
    same reason RSCHED_CONFIG is a variable.
    """
    child = subprocess.run(
        [sys.executable, "-c",
         "from rsched.readmodels.stats.util_calls import snapshot_path; print(snapshot_path())"],
        capture_output=True, text=True, timeout=60, check=True)
    assert tmp_path in Path(child.stdout.strip()).parents


def test_the_real_state_dir_is_on_the_production_floor():
    """The floor: `_instance_paths` is computed at IMPORT, before the fixture redirects the
    variable, so what it protects is the operator's real dir even though every test runs
    under the hermetic one.
    """
    assert str(REAL_STATE_DIR) in guard._EXACT or any(
        str(REAL_STATE_DIR).startswith(p.rstrip(os.sep)) for p in guard._PREFIXES), (
        f"{REAL_STATE_DIR} is not protected — a test that resolves the real snapshot path "
        "would overwrite it silently, which is what F684 measured")


def test_a_write_to_the_real_snapshot_is_refused(monkeypatch):
    """What the floor buys: a test that reaches the real path — by resolving it without the
    fence, as `snapshot_path()` did — is stopped rather than quietly believed.
    """
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: Path(expand("~"))))
    target = snapshot_path()
    assert target.parent == REAL_STATE_DIR, "this test is asserting about the wrong path"
    with pytest.raises(guard.ProductionWriteError):
        target.write_text("{}", encoding="utf-8")


def test_a_finished_engine_run_leaves_the_real_snapshot_untouched(make_routine, scripted,
                                                                  tmp_path):
    """The shape that caused it, end to end: a complete engine run over a fake home. Before
    the fence this rewrote the live snapshot; now the file it writes is the tmp one, and the
    real one is not even reachable.
    """
    from helpers import server_for
    from rsched.engine.loop.runtime import run_routine
    from scripted_endpoint import finish, write_file

    before = REAL_STATE_DIR.stat().st_mtime_ns if REAL_STATE_DIR.is_dir() else None
    d = make_routine(slug="statr")
    scripted([write_file("state/a.txt"), finish()])
    server = server_for(d)
    status, _run_dir = run_routine(d, server, run_ts="20260905-090000")
    assert status == "ok"

    # the snapshot this process can write is the hermetic one…
    written = write_util_stats_snapshot(server)
    assert isinstance(written, dict)
    assert tmp_path in snapshot_path().parents
    assert snapshot_path().is_file()
    # …and the operator's own state dir was not touched by any of it
    after = REAL_STATE_DIR.stat().st_mtime_ns if REAL_STATE_DIR.is_dir() else None
    assert after == before
