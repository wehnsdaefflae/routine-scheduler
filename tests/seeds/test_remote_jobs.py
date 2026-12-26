"""The shell and Python the `remote` util ships to a box, really run: this machine stands in for
the box, a temporary HOME for its login. Covers detached jobs and the fair-share queue of an
exclusive machine.
"""

from __future__ import annotations

import json
import os
import runpy
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from itertools import combinations
from types import SimpleNamespace

import pytest

from helpers import tool
from seed_utils import load_seed_util

pytestmark = pytest.mark.skipif(
    not all(tool(name) for name in ("bash", "setsid", "flock", "timeout", "python3")),
    reason="the shipped shell needs bash, setsid, flock, timeout and python3")

WAIT_S = 30


class Box:
    """The util, with its SSH session replaced by a local shell whose HOME is `home`."""

    def __init__(self, home, monkeypatch):
        self.home = home
        self.remote = load_seed_util("remote")
        monkeypatch.setattr(self.remote, "connect",
                            lambda machine: SimpleNamespace(close=lambda: None))
        monkeypatch.setattr(self.remote, "run_command", self._run)
        monkeypatch.setattr(self.remote, "QUEUE_POLL_S", 1)
        self.plain = self.remote.Machine(name="box")
        self.gpu = self.remote.Machine(name="gpu", exclusive=True)

    def _run(self, client, command, timeout, cwd=""):
        # failglob: a login shell such as zsh aborts the whole command on an unmatched pattern
        done = subprocess.run(["bash", "-O", "failglob", "-c", command], capture_output=True,
                              text=True, timeout=timeout, check=False,
                              env={**os.environ, "HOME": self.home})
        return done.returncode, done.stdout, done.stderr

    def submit(self, machine, command: str, **kw) -> str:
        return self.remote.cmd_submit(machine, command, kw.pop("cwd", ""), "", **kw)["job"]

    def status(self, machine, job: str) -> dict:
        out = self.remote.cmd_status(machine, job)
        assert (out.pop("command"), out.pop("machine"), out.pop("job")) == (
            "status", machine.name, job)
        return out

    def until(self, machine, job: str, state: str) -> dict:
        """Poll until the job is in `state`; its status then."""
        end = time.monotonic() + WAIT_S
        while (now := self.status(machine, job))["state"] != state:
            assert time.monotonic() < end, f"waiting for {state!r}, still {now}"
            time.sleep(0.1)
        return now

    def job_file(self, job: str, name: str):
        return self.home / self.remote.JOBS_DIR / job / name

    def ticket(self, job: str) -> str:
        (path,) = self.home.glob(f"{self.remote.QUEUE_DIR}/tickets/*-{job}.json")
        return path.read_text(encoding="utf-8")

    def close(self) -> None:
        """Kill whatever process group a test's jobs still have."""
        for pgid in self.home.glob(f"{self.remote.JOBS_DIR}/*/pgid"):
            try:
                os.killpg(int(pgid.read_text(encoding="utf-8")), signal.SIGKILL)
            except (OSError, ValueError):
                continue


@pytest.fixture
def box(tmp_path, monkeypatch):
    it = Box(tmp_path, monkeypatch)
    yield it
    it.close()


RUNNING = {"state": "running", "exit": None, "started": True}
QUEUED = {"state": "queued", "exit": None, "started": False}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# ----------------------------------------------------------------------------- detached jobs ---

def test_a_job_keeps_its_streams_and_its_own_exit_code(box):
    (box.home / "my data").mkdir()
    job = box.submit(box.plain, "pwd; echo oops >&2; exit 3", cwd="~/my data")
    assert box.until(box.plain, job, "done") == {"state": "done", "exit": 3}
    logs = box.remote.cmd_logs(box.plain, job, 8000)
    assert logs["stdout"] == str((box.home / "my data").resolve())
    assert logs["stderr"] == "oops"


def test_logs_count_bytes_or_lines(box):
    job = box.submit(box.plain, "printf 'one\\ntwo\\nthree\\n'")
    box.until(box.plain, job, "done")
    assert box.remote.cmd_logs(box.plain, job, 6)["stdout"] == "three"
    assert box.remote.cmd_logs(box.plain, job, 6, 2)["stdout"] == "two\nthree"


def test_a_cancelled_job_is_stopped_having_run(box):
    job = box.submit(box.plain, "sleep 60")
    assert box.until(box.plain, job, "running") == RUNNING
    assert box.remote.cmd_cancel(box.plain, job)["result"] == "cancelled"
    assert box.status(box.plain, job) == {"state": "stopped", "exit": None, "started": False,
                                          "ran": True}
    assert box.remote.cmd_cancel(box.plain, job)["result"] == "not running"


def test_a_job_directory_without_a_launch_is_pending_and_no_directory_is_no_job(box):
    box.job_file("j1", "").mkdir(parents=True)
    assert box.status(box.plain, "j1") == {"state": "pending", "exit": None, "started": False}
    assert box.status(box.plain, "j2") == {"state": "nojob", "exit": None}


def test_the_webhook_is_told_the_job_and_its_exit_code(box, monkeypatch):
    curl = box.home / ".local/bin/curl"     # where every shipped command looks first
    curl.parent.mkdir(parents=True)
    curl.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/posted"\n', encoding="utf-8")
    curl.chmod(0o755)
    url = "https://x.test/hook?a='b'&c=$d"
    out = box.remote.cmd_submit(box.plain, "exit 4", "", url)
    assert out["notify_webhook"] == url
    end = time.monotonic() + WAIT_S
    posted = box.home / "posted"
    while not (posted.exists() and "exit" in posted.read_text(encoding="utf-8")):
        assert time.monotonic() < end
        time.sleep(0.1)
    args = posted.read_text(encoding="utf-8").splitlines()
    assert url in args
    assert json.loads(args[-1]) == {"job": out["job"], "exit": 4}


# ----------------------------------------------------------------------- an exclusive machine ---

@pytest.mark.slow     # waits for real queued jobs
def test_a_job_waiting_its_turn_is_queued_not_running(box):
    """Its wrapper is alive and has written the process group, so only the ticket can say that
    the payload has not started."""
    first = box.submit(box.gpu, "sleep 60")
    box.until(box.gpu, first, "running")
    second = box.submit(box.gpu, "echo ran")
    end = time.monotonic() + WAIT_S
    while not box.job_file(second, "pgid").exists():
        assert time.monotonic() < end
        time.sleep(0.05)
    assert box.status(box.gpu, second) == QUEUED
    assert box.status(box.gpu, first) == RUNNING
    box.remote.cmd_cancel(box.gpu, first)
    assert box.until(box.gpu, second, "done") == {"state": "done", "exit": 0}


@pytest.mark.slow     # waits for real queued jobs
def test_a_job_cancelled_while_it_waited_never_ran(box):
    first = box.submit(box.gpu, "sleep 60")
    box.until(box.gpu, first, "running")
    second = box.submit(box.gpu, "echo ran")
    end = time.monotonic() + WAIT_S
    while '"pgid"' not in box.ticket(second):     # before that, the wrapper itself ends the job
        assert time.monotonic() < end
        time.sleep(0.05)
    assert box.status(box.gpu, second) == QUEUED
    out = box.remote.cmd_queue(box.gpu, second)
    assert (out["cancelled"], out["result"]) == (second, "cancelled")
    assert [t["job"] for t in out["tickets"]] == [first]
    assert box.until(box.gpu, second, "stopped") == {"state": "stopped", "exit": None,
                                                     "started": False, "ran": False}


@pytest.mark.slow     # waits for real queued jobs
@pytest.mark.parametrize("by_ticket", [False, True])
def test_cancelling_a_queued_machines_job_ends_the_payload_itself(box, by_ticket):
    """Not only the wrapper that waited for it: a payload in a process group of its own would stay
    on the card while the next job starts beside it."""
    job = box.submit(box.gpu, "echo $BASHPID; exec sleep 60")
    box.until(box.gpu, job, "running")
    end = time.monotonic() + WAIT_S
    while not (pid := box.remote.cmd_logs(box.gpu, job, 100)["stdout"]):
        assert time.monotonic() < end
        time.sleep(0.05)
    if by_ticket:
        assert box.remote.cmd_queue(box.gpu, job)["result"] == "cancelled"
    else:
        assert box.remote.cmd_cancel(box.gpu, job)["result"] == "cancelled"
    assert box.until(box.gpu, job, "stopped")["ran"] is True
    assert not _alive(int(pid))
    assert box.remote.cmd_queue(box.gpu, "")["tickets"] == []


@pytest.mark.slow     # waits for a job's deadline
def test_a_job_past_its_deadline_is_killed_and_frees_the_machine(box, monkeypatch):
    build = box.remote.build_wrapper     # `submit` grants a minute at least
    monkeypatch.setattr(box.remote, "build_wrapper", lambda job, root, _s: build(job, root, 1))
    job = box.submit(box.gpu, "sleep 60")
    assert box.until(box.gpu, job, "done") == {"state": "done", "exit": 124}
    end = time.monotonic() + WAIT_S
    while box.remote.cmd_queue(box.gpu, "")["tickets"]:
        assert time.monotonic() < end
        time.sleep(0.1)


def test_reading_a_machine_never_submitted_to_is_an_empty_queue(box):
    assert box.remote.cmd_queue(box.gpu, "") == {"command": "queue", "machine": "gpu",
                                                 "exclusive": True, "tickets": []}


# ------------------------------------------------------------------------- the fair-share order ---

@pytest.fixture(scope="module")
def fair_share_order(tmp_path_factory):
    """The function out of the script the box runs, the only copy there is."""
    script = tmp_path_factory.mktemp("box") / "queue.py"
    script.write_text(load_seed_util("remote").QUEUE_SCRIPT, encoding="utf-8")
    return runpy.run_path(str(script))["fair_share_order"]


# every subset of a pool that interleaves three holders, plus the shapes a damaged ticket has
POOL = [{"holder": h, "job": f"j{n}", "submitted": f"2026-09-0{n}"}
        for n, h in enumerate("aabcab", start=1)]
CASES = [list(c) for k in range(len(POOL) + 1) for c in combinations(POOL, k)] + [
    [{"job": "nameless", "submitted": "1"}, {"holder": "a", "job": "j", "submitted": "2"}],
    [{"holder": "a", "job": "undated"}, {"holder": "b", "job": "dated", "submitted": "1"}],
]


def test_every_queue_is_ordered_whatever_order_the_box_lists_it_in(fair_share_order):
    """The order is a property of the tickets, never of the listing: each ticket appears exactly
    once, a holder's own jobs run oldest first (FIFO within one), and no holder runs a second job
    while another holder that has one waiting has not yet run its first (round-robin)."""
    for tickets in CASES:
        out = fair_share_order(tickets)
        assert out == fair_share_order(tickets[::-1]), tickets
        assert sorted(map(repr, out)) == sorted(map(repr, tickets))
        dated = [t for t in out if t.get("holder") and t.get("submitted")]
        for holder in {t["holder"] for t in dated}:
            mine = [t["submitted"] for t in dated if t["holder"] == holder]
            assert mine == sorted(mine), (holder, out)
        holders = [t["holder"] for t in dated]
        first_seconds = next((i for i, h in enumerate(holders) if holders[:i].count(h) == 1),
                             len(holders))
        assert len(set(holders[:first_seconds])) == first_seconds, out


def test_one_routines_three_jobs_do_not_starve_anothers_one(box):
    """The on-box script over its life: three jobs of one routine and one of another, a ticket past
    its deadline, and the turn just spent remembered, so the other routine goes next."""
    queue = box.home / box.remote.QUEUE_DIR
    (queue / "tickets").mkdir(parents=True)
    script = queue / "queue.py"
    script.write_text(box.remote.QUEUE_SCRIPT, encoding="utf-8")
    now = datetime.now(UTC)
    # no process group here: pruning an expired ticket signals the one it records
    for holder, job, ago, life in (("funscript", "f1", 40, 3600), ("funscript", "f2", 30, 3600),
                                   ("funscript", "f3", 20, 3600), ("voice", "v1", 10, 3600),
                                   ("stale", "z9", 7200, 60)):
        stamp = (now - timedelta(seconds=ago)).isoformat()
        (queue / "tickets" / box.remote.ticket_name(holder, job, stamp)).write_text(
            json.dumps({"holder": holder, "job": job, "submitted": stamp, "deadline_s": life,
                        "est_min": 0, "state": "waiting"}), encoding="utf-8")

    def q(*args: str) -> str:
        return subprocess.run([sys.executable, str(script), *args], capture_output=True,
                              text=True, check=True).stdout.strip()

    def jobs() -> list[str]:
        return [t["job"] for t in json.loads(q("list"))]

    group = str(os.getpgrp())
    assert jobs() == ["f1", "v1", "f2", "f3"]
    assert (q("head", "f1", group), q("head", "v1", group), q("head", "z9", group)) == (
        "yes", "no", "gone")
    assert q("claim", "f1") == ""
    assert [t["job"] for t in json.loads(q("list")) if t["state"] == "running"] == ["f1"]
    assert q("drop", "f1") == "dropped"
    assert jobs() == ["v1", "f2", "f3"]
    assert q("head", "v1", group) == "yes"
    # a ticket that never started spends no turn
    assert q("drop", "f2") == "dropped"
    assert jobs() == ["v1", "f3"]
