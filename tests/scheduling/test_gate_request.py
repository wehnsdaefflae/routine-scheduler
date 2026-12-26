"""What crosses from the daemon to the gate's child, and what the checks' jail lets them touch."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from gate_admission import earlier, ok_run, use
from rsched.config import RoutineConfig
from rsched.core.paths import atomic_write_json
from rsched.sandbox import sandbox
from rsched.scheduling.gates import builtin, prepare

#: UTC+14 all year, and UTC-11 all year: at any instant at least one of them is on another date
#: than the server, which these tests run in UTC.
AHEAD, BEHIND = "Pacific/Kiritimati", "Pacific/Pago_Pago"


def _asked(cfg, server, monkeypatch) -> dict:
    """The context the kit is handed after `request()` went through the child's stdin."""
    ran: list[list[str]] = []
    raw = prepare.request(cfg, server, run_id="gate-test:20260101-000000", reason="schedule",
                          mode="checks")
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw.decode()))
    monkeypatch.setattr(prepare, "_exec", lambda _cfg, cmd, _env: ran.append(cmd))
    monkeypatch.setattr(prepare, "_wrap", lambda cmd, *_a, **_kw: cmd)
    monkeypatch.setattr(prepare, "_answer", lambda *a, **_kw: pytest.fail(f"no check asked: {a}"))
    # `_exec` replaces the process; here it returns, and the child runs on into the script path
    monkeypatch.setattr(prepare, "prepare_script", lambda *_a: ([], {}))
    prepare.child_main()
    return json.loads(ran[0][-1])


@pytest.mark.parametrize(("tz", "hours"), [(AHEAD, 14), (BEHIND, -11)])
def test_a_scheduled_fires_checks_read_the_routines_own_clock(setup_gate, monkeypatch, tz, hours):
    """A gate that reads the wrong day answers "no work" on the day there is some, and that
    skips the fire. The zone has to survive the pipe, not only the function behind it."""
    cfg, server, _ = setup_gate
    cfg = cfg.model_copy(update={"tz": tz})
    use(cfg, {"kind": "weekdays", "days": [0]}, {"kind": "max_quiet", "days": 7})
    now = datetime.fromisoformat(_asked(cfg, server, monkeypatch)["now"])
    assert now.utcoffset() == timedelta(hours=hours)


def test_the_request_carries_every_field_the_child_reads(setup_gate):
    """The round trip whole: what is left out comes back as a default, in silence."""
    cfg, server, _ = setup_gate
    cfg = cfg.model_copy(update={"tz": AHEAD, "capabilities": {"jobs": "on"},
                                 "grants": {"secret:FOO": True}})
    back = RoutineConfig.model_validate(json.loads(prepare.request(
        cfg, server, run_id="r:1", reason="schedule", mode="checks"))["routine"])
    for field in ("slug", "dir", "tz", "grants", "fs_read_roots", "fs_write_roots", "run_gate",
                  "capabilities"):
        assert getattr(back, field) == getattr(cfg, field), field


def test_a_jobs_wake_date_comes_on_the_routines_calendar(tmp_path, monkeypatch):
    """The jobs clock behind the same request: due where the routine is, not where the server is."""
    seen = {}
    monkeypatch.setattr(builtin.jobs, "clock_due",
                        lambda _dir, _checks, *, today, now: seen.update(today=today, now=now))
    builtin.jobs_clock_reason(SimpleNamespace(tz=AHEAD, dir=tmp_path), [])
    assert seen["now"].utcoffset() == timedelta(hours=14)
    assert seen["today"] == (datetime.now(UTC) + timedelta(hours=14)).date()


@pytest.fixture
def scratch_unmounted(monkeypatch):
    """Every jail mounts the temp dir writable, and a test's routine lives in it: without that
    mount the kernel's answer is about the routine's own directory."""
    if not sandbox.available():
        pytest.skip("Landlock unavailable on this kernel — the jail cannot engage")
    scratch, real = Path(tempfile.gettempdir()).resolve(), sandbox.toolchain

    def toolchain():
        ro, rw = real()
        return ro, [r for r in rw if not scratch.is_relative_to(Path(r).resolve())]

    monkeypatch.setattr(sandbox, "toolchain", toolchain)


@pytest.mark.usefixtures("scratch_unmounted")
def test_a_check_can_read_the_routines_files_and_change_none(setup_gate):
    """A check answers a question. Its jail reads the routine's own directory — the state and the
    folders a check names — and writes nowhere in it, sealed or not."""
    cfg, server, _ = setup_gate
    state = cfg.dir / "state" / "phase.json"
    atomic_write_json(state, {"phase": "waiting"})
    (cfg.dir / "runs" / "20250101-000000").mkdir(parents=True)
    (cfg.dir / "runs" / "20250101-000000" / "result.md").write_text("old", encoding="utf-8")
    ok_run(cfg, earlier())
    use(cfg, {"kind": "state", "file": "state/phase.json", "key": "phase",
              "idle_values": ["waiting"]}, {"kind": "max_quiet", "days": 7})
    cmd, env, early = prepare.prepare_checks(cfg, server, {}, "gate-test:20990101-000000")
    assert early == ""
    probe = f"""
import pathlib
own = pathlib.Path({str(cfg.dir)!r})
print("read", "waiting" in (own / "state/phase.json").read_text())
for name in ("state/phase.json", "state/new.json", "scripts/admit.py"):
    try:
        (own / name).write_text("changed")
        print("wrote", name)
    except PermissionError:
        pass
try:
    print("history", (own / "runs/20250101-000000/result.md").read_text())
except PermissionError:
    pass
"""
    jail = cmd[:cmd.index("--") + 1]
    done = subprocess.run([*jail, sys.executable, "-I", "-c", probe], env=env, cwd=cfg.dir,
                          capture_output=True, text=True, timeout=60, check=False)
    assert done.stdout.splitlines() == ["read True"], done.stderr
    # and the checks themselves still answer from inside it
    answer = subprocess.run(cmd, env=env, cwd=cfg.dir, capture_output=True, text=True,
                            timeout=60, check=False)
    assert json.loads(answer.stdout)["decision"] == "skip", answer.stderr


@pytest.mark.usefixtures("scratch_unmounted")
def test_a_check_over_the_routines_own_directory_still_lists_it(setup_gate):
    """`paths: ["."]` names the directory itself, which the jail must let the check list."""
    cfg, server, _ = setup_gate
    ok_run(cfg, earlier())
    use(cfg, {"kind": "files_changed", "paths": ["."], "glob": "*.intake"},
        {"kind": "max_quiet", "days": 7})
    cmd, env, _early = prepare.prepare_checks(cfg, server, {}, "gate-test:20990101-000000")
    answer = subprocess.run(cmd, env=env, cwd=cfg.dir, capture_output=True, text=True,
                            timeout=60, check=False)
    assert json.loads(answer.stdout)["decision"] == "skip", answer.stdout + answer.stderr
