"""An exclusive machine's compute is QUEUED, not locked: the box keeps the order, the daemon keeps a
mirror of it, and a queue that cannot be read is UNKNOWN to a run and never FREE."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from rsched.machines import jobqueue as mq


def _t(holder: str, job: str, submitted: str, **extra) -> dict:
    return {"holder": holder, "job": job, "submitted": submitted, **extra}


# ---- the position --------------------------------------------------------------------------------

def test_position_reads_the_order_it_is_given_and_never_re_sorts():
    """The mirror holds what the BOX returned, already in the box's own order — computed over
    the whole round, the turns already spent included. Here f1 has run and been retired, so the
    box puts v1 next even though f2 and f3 were submitted earlier; nothing in these live
    tickets shows why, so any order derived from them alone would put f2 first."""
    ordered = [_t("v", "v1", "4"), _t("f", "f2", "2"), _t("f", "f3", "3")]
    assert mq.position_of(ordered, "v1") == 1
    assert mq.position_of(ordered, "f2") == 2
    assert mq.position_of(ordered, "f3") == 3
    assert mq.position_of(ordered, "ghost") is None


def test_an_empty_queue_has_no_positions():
    assert mq.position_of([], "x") is None


# ---- the mirror --------------------------------------------------------------------------------

def test_the_mirror_round_trips(tmp_path):
    mq.save(tmp_path, "gpu-box", [_t("funscript", "f1", "1", state="running")])
    doc = mq.load(tmp_path, "gpu-box")
    assert doc["machine"] == "gpu-box" and doc["stale"] is False
    assert [t["job"] for t in doc["tickets"]] == ["f1"]


def test_a_machine_never_read_is_stale_not_empty(tmp_path):
    """An absent mirror must not read as a free machine — that is the exact mistake that would
    cause the collision this exists to prevent."""
    doc = mq.load(tmp_path, "never-seen")
    assert doc["stale"] is True and doc["tickets"] == []


def test_an_old_mirror_goes_stale(tmp_path):
    mq.save(tmp_path, "gpu-box", [])
    path = mq.mirror_path(tmp_path, "gpu-box")
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["fetched"] = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert mq.load(tmp_path, "gpu-box")["stale"] is True


# ---- what the run is told ------------------------------------------------------------------------

def test_a_free_machine_says_so(tmp_path):
    mq.save(tmp_path, "gpu-box", [])
    assert "COMPUTE FREE" in mq.capability_note(tmp_path, "gpu-box", "funscript")


def test_a_queued_machine_names_the_run_own_position(tmp_path):
    # saved in the box's order, which is what the mirror always holds
    mq.save(tmp_path, "gpu-box", [
        _t("voice", "v1", "1", state="running"),
        _t("funscript", "f1", "2"), _t("funscript", "f2", "3")])
    note = mq.capability_note(tmp_path, "gpu-box", "funscript")
    assert "COMPUTE QUEUED" in note
    assert "3 job(s) queued" in note
    assert "voice is running now" in note
    assert "yours: #2, #3" in note
    # the load-bearing half: a queued job costs the run nothing, so do other work
    assert "does NOT block this run" in note


def test_an_unreachable_machine_reads_as_unknown_never_as_free(tmp_path):
    mq.save(tmp_path, "gpu-box", [], error="ssh: connect: no route to host")
    note = mq.capability_note(tmp_path, "gpu-box", "funscript")
    assert "COMPUTE QUEUE UNKNOWN" in note and "no route to host" in note
    assert "FREE" not in note


def test_a_mirror_without_a_readable_queue_is_unknown_never_free(tmp_path):
    """The mirror is derived state anyone may delete or mangle: a fresh stamp over a missing or
    misshapen `tickets` is no empty queue."""
    path = mq.mirror_path(tmp_path, "gpu-box")
    fresh = datetime.now(UTC).isoformat()
    for doc in ({"machine": "gpu-box", "fetched": fresh, "error": ""},
                {"machine": "gpu-box", "fetched": fresh, "error": "", "tickets": {"j": 1}}):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc), encoding="utf-8")
        note = mq.capability_note(tmp_path, "gpu-box", "funscript")
        assert "COMPUTE QUEUE UNKNOWN" in note and "FREE" not in note


def test_a_naive_fetched_stamp_is_stale_not_a_crash(tmp_path):
    """The note is written while a bound routine's prompt is composed, so it never raises."""
    path = mq.mirror_path(tmp_path, "gpu-box")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"machine": "gpu-box", "fetched": "2026-09-30T10:00:00",
                                "tickets": [], "error": ""}), encoding="utf-8")
    assert mq.load(tmp_path, "gpu-box")["stale"] is True
    assert "COMPUTE QUEUE UNKNOWN" in mq.capability_note(tmp_path, "gpu-box", "funscript")


def test_a_stale_mirror_also_reads_as_unknown(tmp_path):
    note = mq.capability_note(tmp_path, "never-seen", "funscript")
    assert "COMPUTE QUEUE UNKNOWN" in note and "FREE" not in note


# ---- the refresh -------------------------------------------------------------------------------

def test_refresh_is_a_noop_without_an_exclusive_machine(tmp_path):
    server = SimpleNamespace(routines_home=tmp_path,
                             machines={"box": SimpleNamespace(exclusive=False)})
    assert mq.refresh(server) == {}


def _exclusive_server(tmp_path, monkeypatch, run_util, *, keys=None):
    """A server with one exclusive machine; `resolve_machines` owns the shapes the util reads, the
    metadata list and `{machine NAME: PEM}`."""
    mac = SimpleNamespace(exclusive=True, key_var="", name="gpu-box", host="h", user="u",
                          port=22, host_key="", workdir="", share="", description="", tags=[])
    monkeypatch.setattr("rsched.machines.bindings.resolve_machines",
                        lambda names, catalog, secrets: ([{"name": n} for n in names],
                                                         keys or {}, []))
    monkeypatch.setattr("rsched.sandbox.sandbox.base_policy", lambda s: None)
    monkeypatch.setattr("rsched.execution.utils_run.run_util", run_util)
    return SimpleNamespace(routines_home=tmp_path, libraries_home=tmp_path / "lib",
                           machines={"gpu-box": mac})


def test_a_util_that_cannot_answer_records_why(tmp_path, monkeypatch):
    """A `remote` util too old to know the verb is one such: the mirror holds a reason, not an empty
    queue."""
    server = _exclusive_server(tmp_path, monkeypatch,
                               lambda *a, **k: (2, "", "unknown command 'queue'"))
    out = mq.refresh(server)
    assert out["gpu-box"]["tickets"] == []
    assert "unknown command" in out["gpu-box"]["error"]
    assert "UNKNOWN" in mq.capability_note(tmp_path, "gpu-box", "funscript")


def test_refresh_hands_the_util_the_shapes_the_resolver_defines(tmp_path, monkeypatch):
    """The util looks its key up by MACHINE NAME, never by the name of the secret;
    `bindings.resolve_machines` is the one owner of that shape."""
    seen = {}

    def fake_run(lib, util, args, *, timeout, policy, extra_secrets):
        seen.update(extra_secrets)
        return 0, json.dumps({"tickets": []}), ""

    mq.refresh(_exclusive_server(tmp_path, monkeypatch, fake_run, keys={"gpu-box": "PEM"}))
    # keyed by the machine NAME, which is what the util looks the PEM up under
    assert json.loads(seen["RSCHED_MACHINE_KEYS"]) == {"gpu-box": "PEM"}
    assert json.loads(seen["RSCHED_MACHINES"]) == [{"name": "gpu-box"}]


def _age_the_mirror(tmp_path, machine: str, seconds: float) -> None:
    path = mq.mirror_path(tmp_path, machine)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["fetched"] = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()
    path.write_text(json.dumps(raw), encoding="utf-8")


def test_a_fresh_mirror_is_not_re_read(tmp_path, monkeypatch):
    """The rate is set by what READERS tolerate, not by the 5s tick that notices."""
    calls: list[list[str]] = []

    def fake_run(lib, util, args, **kw):
        calls.append(args)
        return 0, json.dumps({"tickets": []}), ""

    server = _exclusive_server(tmp_path, monkeypatch, fake_run)
    assert mq.refresh(server)["gpu-box"]["tickets"] == []
    assert mq.refresh(server) == {}      # the mirror is seconds old — nothing to ask the box
    assert len(calls) == 1


def test_a_mirror_past_its_ttl_is_read_again(tmp_path, monkeypatch):
    calls: list[list[str]] = []

    def fake_run(lib, util, args, **kw):
        calls.append(args)
        return 0, json.dumps({"tickets": []}), ""

    server = _exclusive_server(tmp_path, monkeypatch, fake_run)
    mq.refresh(server)
    _age_the_mirror(tmp_path, "gpu-box", mq.REFRESH_AFTER_S + 5)
    assert "gpu-box" in mq.refresh(server)
    assert len(calls) == 2


def test_an_unreachable_box_is_logged_once_not_once_a_minute(tmp_path, monkeypatch, caplog):
    """A box that is down stays down for hours. Only the TRANSITION is worth a daemon-log line —
    the mirror itself carries the current reason for every reader."""
    server = _exclusive_server(tmp_path, monkeypatch,
                              lambda *a, **k: (1, "", "connect: timed out"))
    with caplog.at_level("WARNING", logger="rsched.machines.jobqueue"):
        mq.refresh(server)
        _age_the_mirror(tmp_path, "gpu-box", mq.REFRESH_AFTER_S + 5)
        mq.refresh(server)
    assert sum("queue unreadable" in r.getMessage() for r in caplog.records) == 1
