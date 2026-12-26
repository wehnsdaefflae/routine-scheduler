"""Why a run's process is gone: one classifier, read by the daemon and by the engine, so the two never
name the same death differently."""

from __future__ import annotations

import pytest

from rsched.runs import deathcause

HOST_RAM_KB = 32_000_000


@pytest.mark.parametrize(("rc", "evidence", "cause"), [
    (-15, {}, "signal_kill"),
    (1, {}, "engine_crash"),
    (0, {}, "no_finish"),
    (None, {}, "unknown"),
    # a peak far below the host's RAM did not run out of memory, whatever -9 suggests
    (-9, {"vm_hwm_kb": 61_716}, "signal_kill"),
    (-9, {"vm_hwm_kb": 7_500_000}, "oom_kill"),
    # no sample is no evidence against it
    (-9, {}, "oom_kill"),
    (-9, {"vm_hwm_kb": None}, "oom_kill"),
    # a person's abort is one whatever signal carried it out, at whatever peak
    (-9, {"user_cancel": True}, "user_abort"),
    (-9, {"vm_hwm_kb": 7_500_000, "user_cancel": True}, "user_abort"),
])
def test_each_death_is_named_by_what_to_look_into_next(monkeypatch, rc, evidence, cause):
    """An OOM is a memory problem, a clean exit without a finish an engine defect, an abort
    nothing at all."""
    monkeypatch.setattr(deathcause, "_host_ram_kb", lambda: HOST_RAM_KB)
    assert deathcause.classify_cause(rc, **evidence) == cause


def test_a_peak_is_no_evidence_when_the_hosts_ram_is_unknown(monkeypatch):
    monkeypatch.setattr(deathcause, "_host_ram_kb", lambda: None)
    assert deathcause.classify_cause(-9, vm_hwm_kb=61_716) == "oom_kill"


@pytest.mark.parametrize(("meminfo", "total"), [
    ("MemAvailable:    1024 kB\nMemTotal:     8192000 kB\nSwapTotal:    4096 kB\n", 8_192_000),
    ("MemTotal:\n", None),
    (None, None),
])
def test_the_hosts_ram_is_its_total_and_an_unreadable_one_is_unknown(
        tmp_path, monkeypatch, meminfo, total):
    """The total is the ceiling a peak is compared with. What is free right now would call a modest
    peak an OOM on a loaded box."""
    path = tmp_path / "meminfo"
    if meminfo is not None:
        path.write_text(meminfo, encoding="utf-8")
    monkeypatch.setattr(deathcause, "Path", {"/proc/meminfo": path}.__getitem__)
    assert deathcause._host_ram_kb() == total
