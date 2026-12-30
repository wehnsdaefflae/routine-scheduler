"""A test session over its memory cap is ended by its own watchdog, once, with a message that says
whose memory it was — so the kernel never picks a live routine run (tests/support/memgate.py)."""

from __future__ import annotations

import os
import signal
import types

import pytest

import memgate


def _sampled(*holds: float, cap: int = 1000, session: float | None = None,
             ceiling: int | None = None):
    """A watchdog that has sampled each of `holds`: (it, the signals it sent, what it said)."""
    readings, sent, said = iter(holds), [], []
    dog = memgate.Watchdog(cap=cap, pid=4242, ceiling=ceiling, read=lambda _pid: next(readings),
                           read_session=lambda _pid: session,
                           kill=lambda pid, sig: sent.append((pid, sig)), warn=said.append)
    for _ in holds:
        dog.sample()
    return dog, sent, "".join(said)


@pytest.mark.parametrize(("holds", "killed_at"), [
    ([100, 400, 999, 0.0], None),      # 0.0 is a box with no cgroup to read: never over a cap
    ([500], None),
    ([500, 1500, 1600, 1700], 1500),
])
def test_an_overrun_is_interrupted_once_however_long_it_lasts(holds, killed_at):
    """SIGINT, so pytest stops its workers and still reports; once, so an overrun that lasts is
    not signalled at every sample."""
    dog, sent, _said = _sampled(*holds)
    assert dog.killed_at_mb == killed_at
    assert sent == ([(4242, signal.SIGINT)] if killed_at else [])


@pytest.mark.parametrize(("held", "session", "says", "never_says"), [
    pytest.param(5186.0, 2970.0, ["this CGROUP holds 5186 MB", "holds only 2970 MB, INSIDE that cap",
                                  "other processes in the same cgroup",
                                  "narrower selection will not help"], [], id="co-tenant"),
    pytest.param(4000.0, 3900.0, ["holds 3900 MB, over the cap by itself",
                                  "re-measure PER_WORKER_HOLD_MB"], ["INSIDE that cap"],
                 id="the-suite"),
    pytest.param(4000.0, None, ["check what else shares this cgroup"], ["process tree holds"],
                 id="unreadable-proc"),
])
def test_the_message_says_whose_memory_it_was(held, session, says, never_says):
    """The cap is charged to the session but the reading is the whole cgroup's, and the two call
    for opposite actions. Where the session's share cannot be read, no figure is claimed."""
    _dog, _sent, message = _sampled(held, cap=3328, session=session)
    assert [s for s in says if s not in message] == [], message
    assert [s for s in never_says if s in message] == [], message


@pytest.mark.parametrize(("held", "cap", "session", "ceiling", "ended"), [
    pytest.param(3334.0, 3328, 1204.0, 5120, False, id="a-co-tenant-while-the-cgroup-has-room"),
    pytest.param(3329.0, 3328, 1158.0, 5120, False, id="one-mb-over-the-charge"),
    pytest.param(4300.0, 3328, 1200.0, 5120, True, id="a-co-tenant-near-the-real-limit"),
    pytest.param(4000.0, 3328, 3900.0, 5120, True, id="the-suite-past-its-own-charge"),
    pytest.param(4000.0, 3328, None, 5120, True, id="a-share-that-cannot-be-read"),
    pytest.param(1500.0, 1000, 500.0, None, True, id="no-ceiling-to-read"),
])
def test_a_session_inside_its_charge_ends_only_when_the_cgroup_nears_its_limit(
        held, cap, session, ceiling, ended):
    """The charge is the SESSION's measured hold and the reading is the whole cgroup's, so a
    resident co-tenant puts a healthy suite over a cap it never exceeded — on this box the daemon
    alone holds ~1.5 GB of a 5 GB cgroup, and gates died 1 MB over the charge with 1.8 GB free.
    Ending the session is what protects a live routine run from the kernel, so it still happens
    when the suite's own tree is past the charge, when that tree cannot be read, and whenever the
    cgroup comes within `RESERVE_MB` of its real limit; it no longer happens for a cgroup with
    room to spare."""
    _dog, sent, _said = _sampled(held, cap=cap, session=session, ceiling=ceiling)
    assert bool(sent) is ended


def test_the_message_names_the_cap_beside_the_cgroups_real_limit():
    """A reader seeing 3328 against 5120 can tell at once that a kill was a policy threshold and
    not memory pressure, which three lost release gates could not be told apart without it."""
    _dog, _sent, message = _sampled(4300.0, cap=3328, session=1200.0, ceiling=5120)
    assert "3328 MB cap" in message and "5120 MB" in message, message


def test_the_watchdog_is_armed_with_the_cgroups_own_limit(monkeypatch):
    """The limit is read where the hold is read, so a session cannot be judged against a ceiling
    from another box or from no measurement at all."""
    armed: list[int | None] = []
    monkeypatch.setattr(memgate.Watchdog, "start",
                        lambda self: armed.append(self.ceiling) or self)
    monkeypatch.setattr(memgate, "wait_for_memory", lambda *_a, **_k: memgate.need_mb("serial"))
    monkeypatch.setattr(memgate, "cgroup_limit_mb", lambda *_a: 5120)
    serial = types.SimpleNamespace(option=types.SimpleNamespace(dist="no", numprocesses=0))
    memgate.wait_for_config(serial, "not ui")
    assert armed == [5120]


def test_the_limit_is_read_from_the_cgroup_and_absent_without_one(tmp_path):
    """`max` is a cgroup with no ceiling, which is no reading rather than an enormous one."""
    (tmp_path / "memory.max").write_text("5368709120\n")
    assert memgate.cgroup_limit_mb(tmp_path) == 5120
    (tmp_path / "memory.max").write_text("max\n")
    assert memgate.cgroup_limit_mb(tmp_path) is None
    assert memgate.cgroup_limit_mb(tmp_path / "missing") is None


def test_the_hold_is_anon_and_swap_never_the_page_cache(tmp_path):
    """The unit the charges were measured in; the kernel drops the cache in `file` at the limit."""
    (tmp_path / "memory.stat").write_text("anon 2097152000\nfile 4000000000\n")
    (tmp_path / "memory.swap.current").write_text("1048576000\n")
    assert memgate.cgroup_hold_mb(0, tmp_path) == 3000.0
    assert memgate.cgroup_hold_mb(0, tmp_path / "missing") == 0.0, "no cgroup, no bound"


def test_a_sessions_own_hold_is_its_process_tree(tmp_path):
    """An xdist worker's memory is the session's, a grandchild's too, and a sibling's is not."""
    page = os.sysconf("SC_PAGE_SIZE")
    for pid, ppid, mb in ((100, 1, 500), (101, 100, 300), (102, 101, 200), (900, 1, 4000)):
        entry = tmp_path / str(pid)
        entry.mkdir()
        (entry / "stat").write_text(f"{pid} (python) S {ppid} 0 0\n")
        (entry / "statm").write_text(f"0 {mb * 1024 * 1024 // page} 0 0 0 0 0\n")
    assert round(memgate.session_hold_mb(100, proc=tmp_path) or 0) == 1000
    assert memgate.session_hold_mb(1, proc=tmp_path / "missing") is None


@pytest.fixture
def armed(monkeypatch):
    """The caps of the watchdogs a session starts."""
    caps: list[int] = []
    monkeypatch.setattr(memgate.Watchdog, "start", lambda self: caps.append(self.cap) or self)
    return caps


@pytest.mark.parametrize("admitted", [memgate.need_mb("fast", 4), 128])
def test_the_cap_is_the_charge_plus_slack_whatever_was_free(monkeypatch, armed, admitted):
    """A stage may hold more than a busy box has free, so a cap at the headroom would end a
    healthy gate — and an admission past the deadline never lowers it below the charge."""
    fast = types.SimpleNamespace(option=types.SimpleNamespace(dist="worksteal", numprocesses=4))
    monkeypatch.setattr(memgate, "wait_for_memory", lambda *_a, **_k: admitted)
    memgate.wait_for_config(fast, "not ui")
    assert armed == [memgate.need_mb("fast", 4) + memgate.SLACK_MB]


def test_switching_the_wait_off_switches_the_watchdog_off(monkeypatch, armed):
    """No admission means nothing is measured, and a cap from no measurement ends sessions."""
    monkeypatch.setenv("RSCHED_TEST_MEM_WAIT", "0")
    assert memgate.wait_for_memory("browser", read=lambda: 1, read_cgroup=lambda: 1,
                                   sleep=lambda _s: pytest.fail("it waited")) is None
    serial = types.SimpleNamespace(option=types.SimpleNamespace(dist="no", numprocesses=0))
    memgate.wait_for_config(serial, "not ui")
    assert armed == []
