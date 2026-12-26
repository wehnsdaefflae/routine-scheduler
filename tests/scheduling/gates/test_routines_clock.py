"""The gate judges on the ROUTINE's calendar. What day it is, and whether a job's wake date has
come, are asked in the zone its schedule fires in, which has to survive the trip to the gate
process: around midnight the server's own date is the wrong one.
"""

from __future__ import annotations

import io
import json
import sys
from datetime import UTC, datetime

import pytest

from gate_admission import earlier, ok_run, use
from rsched.config import RoutineConfig
from rsched.fleet import jobs
from rsched.scheduling.gates import builtin, prepare
from rsched.scheduling.gates.kit import run as kit

#: UTC+14 and UTC-11, both all year. On this Tuesday morning at the server (UTC) it is already
#: Wednesday half past midnight in the one, and still Monday half past eleven in the other.
AHEAD, BEHIND = "Pacific/Kiritimati", "Pacific/Pago_Pago"
SERVER_NOW = datetime(2026, 9, 29, 10, 30, tzinfo=UTC)
MIDNIGHTS = [(AHEAD, "2026-09-30T00:30:00+14:00"), (BEHIND, "2026-09-28T23:30:00-11:00")]


@pytest.fixture
def at_midnight(monkeypatch):
    """The gate's two clocks, stopped at `SERVER_NOW`."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return SERVER_NOW.astimezone(tz)
    monkeypatch.setattr(prepare, "datetime", Clock)
    monkeypatch.setattr(builtin, "datetime", Clock)


def _asked(cfg, server, monkeypatch) -> dict:
    """The context the checks are handed, after `request()` went through the child's stdin."""
    ran: list[list[str]] = []
    raw = prepare.request(cfg, server, run_id="gate-test:20990101-000000", reason="schedule",
                          mode="checks")
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw.decode()))
    monkeypatch.setattr(prepare, "_exec", lambda _cfg, cmd, _env: ran.append(cmd))
    monkeypatch.setattr(prepare, "_wrap", lambda cmd, *_a, **_kw: cmd)
    monkeypatch.setattr(prepare, "_answer", lambda *a, **_kw: pytest.fail(f"no check asked: {a}"))
    # `_exec` replaces the process; here it returns, and the child runs on into the script path
    monkeypatch.setattr(prepare, "prepare_script", lambda *_a: ([], {}))
    prepare.child_main()
    return json.loads(ran[0][-1])


@pytest.mark.usefixtures("at_midnight")
@pytest.mark.parametrize(("tz", "wall"), MIDNIGHTS)
@pytest.mark.parametrize("kind", ["weekdays", "dates"])
def test_a_check_asks_for_the_routines_today_across_midnight(setup_gate, monkeypatch, tz, wall,
                                                             kind):
    """The wrong day answers "no work" on the day there is some, and that skips the fire."""
    cfg, server, _ = setup_gate
    cfg = cfg.model_copy(update={"tz": tz})
    ok_run(cfg, earlier())
    theirs = datetime.fromisoformat(wall)
    decisions = []
    for day in (theirs, SERVER_NOW):
        use(cfg, {"kind": "weekdays", "days": [day.weekday()]} if kind == "weekdays" else
            {"kind": "dates", "from": str(day.date()), "until": str(day.date())})
        context = _asked(cfg, server, monkeypatch)
        assert context["now"] == wall
        context["last_ok"]["started"] = "2026-09-01T00:00:00+00:00"
        decisions.append(kit.evaluate(context)["decision"])
    assert decisions == ["run", "skip"]                  # its own day, and the server's


@pytest.mark.usefixtures("at_midnight")
@pytest.mark.parametrize(("tz", "wall"), MIDNIGHTS)
def test_a_jobs_wake_date_comes_at_the_routines_midnight(tmp_path, tz, wall):
    cfg = RoutineConfig(slug="r", dir=tmp_path, tz=tz)
    (tmp_path / "state").mkdir()
    due = []
    for wake in ("2026-09-28", "2026-09-29", "2026-09-30"):
        jobs.save(tmp_path, {"version": 1, "deleted": [], "run": {}, "jobs": [
            {"id": "a", "title": "A", "brief": "b", "state": "active", "wake": wake}]})
        due.append(bool(builtin.jobs_clock_reason(cfg, [])))
    assert due == [wake <= wall[:10] for wake in ("2026-09-28", "2026-09-29", "2026-09-30")]


def test_the_request_carries_every_field_the_child_reads(setup_gate):
    """What is left out comes back as a default, in silence."""
    cfg, server, _ = setup_gate
    cfg = cfg.model_copy(update={"tz": AHEAD, "capabilities": {"jobs": "on"},
                                 "grants": {"secret:FOO": True}})
    back = RoutineConfig.model_validate(json.loads(prepare.request(
        cfg, server, run_id="r:1", reason="schedule", mode="checks"))["routine"])
    for field in ("slug", "dir", "tz", "grants", "fs_read_roots", "fs_write_roots", "run_gate",
                  "capabilities"):
        assert getattr(back, field) == getattr(cfg, field), field
