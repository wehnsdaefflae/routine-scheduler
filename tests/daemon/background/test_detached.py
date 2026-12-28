"""A detached background task, from the request a conversation spooled to its result back in that
conversation's inbox: each step is taken from what is on disk, so a pass that is repeated, or
interrupted by a restart, neither starts a task twice nor hands one back twice.
"""

import os
import threading

import pytest
import yaml

import rsched.daemon.background.detached as detached_mod
from detached_fakes import (
    DetachedFakeRunner,
    detached_owner,
    detached_request,
    detached_server,
    detached_task,
)
from rsched.config import load_routine
from rsched.core.paths import read_json
from rsched.daemon.background.detached import DetachedManager
from rsched.engine.children import build
from rsched.execution import utils_run
from rsched.messages import inbox
from rsched.utils import library

# ---- intake ---------------------------------------------------------------------------------


async def test_intake_materializes_and_fires(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    fr = DetachedFakeRunner()
    mgr = DetachedManager(server, fr)
    detached_request(server, "bg-1", owner)
    await mgr.tick()
    assert ("bg-1", "detached") in fr.fired
    task_dir = server.background_home / "bg-1"
    assert (task_dir / "main.md").exists() and (task_dir / "routine.yaml").exists()
    ry = yaml.safe_load((task_dir / "routine.yaml").read_text())
    assert ry["owner"] == {"slug": "c-1", "dir": str(owner)}
    assert ry["budgets"]["max_turns"] == 60          # its own budget, not the owner's 10
    assert not (server.background_home / ".requests" / "bg-1.json").exists()  # consumed


async def test_intake_copies_and_strips_owner_capabilities(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    mgr = DetachedManager(server, DetachedFakeRunner())
    detached_request(server, "bg-1", owner)
    await mgr.tick()
    ry = yaml.safe_load((server.background_home / "bg-1" / "routine.yaml").read_text())
    assert ry["fs_write_roots"] == ["/proj"]                       # project access copied
    assert "write_util" not in ry["capabilities"]["actions"]       # gated kinds stripped
    assert "memory_read" not in ry["capabilities"]["actions"]


@pytest.mark.parametrize("owners", ["vm", "landlock", None])
async def test_a_task_runs_where_its_owner_does(tmp_path, owners):
    """The task's config is written key by key, so a key left out would mean the default: the jail,
    for the task of an owner that was moved out of it."""
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    path = owner / "routine.yaml"
    raw = yaml.safe_load(path.read_text())
    path.write_text(yaml.safe_dump({**raw, **({"isolation": owners} if owners else {})}))
    detached_request(server, "bg-1", owner)
    await DetachedManager(server, DetachedFakeRunner()).tick()
    task, _ = load_routine(server.background_home / "bg-1")
    assert task.isolation == (owners or "landlock")


async def test_intake_adds_the_owners_run_granted_folders(tmp_path):
    """A folder the owner conversation was ALLOWED for its run joins the task's roots after the
    owner's config roots, each once — the task can reach what the conversation could."""
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    mgr = DetachedManager(server, DetachedFakeRunner())
    detached_request(server, "bg-1", owner, granted_roots={"fs_read_roots": ["/refs"],
                                                            "fs_write_roots": ["/proj", "/wt"]})
    await mgr.tick()
    ry = yaml.safe_load((server.background_home / "bg-1" / "routine.yaml").read_text())
    assert ry["fs_write_roots"] == ["/proj", "/wt"]
    assert ry["fs_read_roots"] == ["/proj", "/refs"]


async def test_a_task_that_already_has_a_run_is_not_started_again(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    detached_task(server, "bg-1", owner, state="running")   # a run already exists on disk
    fr = DetachedFakeRunner()
    mgr = DetachedManager(server, fr)
    detached_request(server, "bg-1", owner)
    await mgr.tick()
    assert fr.fired == []                            # not re-fired
    assert not (server.background_home / ".requests" / "bg-1.json").exists()  # request consumed


async def test_a_request_withdrawn_while_its_task_is_being_made_never_fires(tmp_path, monkeypatch):
    """The cancel route removes the request file and answers "cancelled"; the manager may have
    read that file already and be making the task in its thread."""
    server = detached_server(tmp_path)
    fr = DetachedFakeRunner()
    mgr = DetachedManager(server, fr)
    detached_request(server, "bg-1", detached_owner(server))
    made = mgr._materialize

    def withdrawn_meanwhile(*args):
        cfg = made(*args)
        (server.background_home / ".requests" / "bg-1.json").unlink()
        return cfg

    monkeypatch.setattr(mgr, "_materialize", withdrawn_meanwhile)
    await mgr.tick()
    assert fr.fired == []
    assert not (server.background_home / "bg-1").exists()


async def test_intake_and_gc_disk_work_runs_off_the_event_loop(tmp_path, monkeypatch):
    """A git call on a stalling disk can take its whole timeout, and removing a task directory is
    as slow as the directory is large: on the loop either stalls every request and tick."""
    loop_thread = threading.current_thread().name
    seen: dict[str, str] = {}
    real_materialize = build.materialize_to_disk

    def recording_materialize(*a, **k):
        seen["materialize"] = threading.current_thread().name
        return real_materialize(*a, **k)

    def recording_rmtree(path, **k):
        seen["rmtree"] = threading.current_thread().name

    monkeypatch.setattr(build, "materialize_to_disk", recording_materialize)
    monkeypatch.setattr(detached_mod.shutil, "rmtree", recording_rmtree)
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    mgr = DetachedManager(server, DetachedFakeRunner())
    detached_request(server, "bg-1", owner)
    await mgr.tick()
    task = detached_task(server, "bg-2", owner)
    await mgr.tick()                                  # delivers bg-2
    for m in (owner / "inbox").glob("msg-bg-bg-2*.json"):
        m.unlink()
    old = (task / "delivered.json").stat().st_mtime - 10_000
    os.utime(task / "delivered.json", (old, old))
    await mgr.tick()                                  # gc's bg-2
    assert seen["materialize"] != loop_thread
    assert seen["rmtree"] != loop_thread


# ---- hand-back ------------------------------------------------------------------------------


async def test_deliver_writes_message_and_artifacts(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    task = detached_task(server, "bg-1", owner, summary="found 42 rows", artifact=True)
    mgr = DetachedManager(server, DetachedFakeRunner())
    await mgr.tick()
    msgs = list((owner / "inbox").glob("msg-bg-*.json"))
    assert len(msgs) == 1
    body = read_json(msgs[0])
    assert body["via"] == "background" and "found 42 rows" in body["text"]
    assert (owner / "artifacts" / "from-bg-bg-1" / "report.md").exists()
    assert (task / "delivered.json").exists()


async def test_deliver_is_idempotent(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    detached_task(server, "bg-1", owner, artifact=True)
    mgr = DetachedManager(server, DetachedFakeRunner())
    await mgr.tick()
    # the owner's run drains the delivery: `delivered.json` is what prevents a second one
    for m in (owner / "inbox").glob("msg-bg-*.json"):
        m.unlink()
    await mgr.tick()
    assert list((owner / "inbox").glob("msg-bg-*.json")) == []


async def test_deliver_drops_when_owner_missing(tmp_path):
    server = detached_server(tmp_path)
    owner = server.conversations_home / "gone"   # never created
    task = detached_task(server, "bg-1", owner)
    mgr = DetachedManager(server, DetachedFakeRunner())
    await mgr.tick()
    assert read_json(task / "delivered.json")["owner"] == "missing"


async def test_crashed_task_delivers_failure(tmp_path):
    """A dead pid behind a `running` status is a crash, and the owner is told so."""
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    detached_task(server, "bg-1", owner, state="running", pid=999999)
    mgr = DetachedManager(server, DetachedFakeRunner())
    await mgr.tick()
    body = read_json(next((owner / "inbox").glob("msg-bg-*.json")))
    assert "failed" in body["text"]


async def test_delivery_makes_no_outbound_send(tmp_path, monkeypatch):
    """The message in the owner's inbox IS the delivery: no channel is pinged, whatever permissions
    the owner holds."""
    sent = []
    monkeypatch.setattr(utils_run, "run_util",
                        lambda home, name, args, **kw: sent.append((name, args)) or (0, "", ""))
    monkeypatch.setattr(library, "exists", lambda home, name: True)

    server = detached_server(tmp_path)
    owner = detached_owner(server, "c-yes", permissions=("memory", "messaging-discord"))
    detached_task(server, "bg-b", owner, summary="scrape ok")
    await DetachedManager(server, DetachedFakeRunner()).tick()
    assert sent == []
    assert list((owner / "inbox").glob("msg-bg-*.json"))


async def test_the_first_pass_after_a_restart_hands_back_what_finished_meanwhile(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    detached_task(server, "bg-1", owner)
    fr = DetachedFakeRunner()
    await DetachedManager(server, fr).reconcile()
    assert list((owner / "inbox").glob("msg-bg-*.json"))
    assert fr.resumed                                # the idle owner is woken


# ---- the wake -------------------------------------------------------------------------------


async def test_wake_resumes_idle_owner(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server, last_state="finished")
    detached_task(server, "bg-1", owner)
    fr = DetachedFakeRunner()
    await DetachedManager(server, fr).tick()
    assert fr.resumed and fr.resumed[0][0] == "c-1" and fr.resumed[0][2] == "detached"


async def test_wake_skips_live_owner(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server, last_state="running")   # a reply is live
    detached_task(server, "bg-1", owner)
    fr = DetachedFakeRunner()
    fr.active["conversations", "c-1"] = "20260715-110000"   # owner active → resume is skipped
    await DetachedManager(server, fr).tick()
    assert fr.resumed == []
    assert list((owner / "inbox").glob("msg-bg-*.json"))   # message left for the live reply


async def test_wake_ignores_freight_a_resumed_leg_never_drains(tmp_path):
    """A resumed leg drains only messages for a live run; a report waits for a fresh one. A wake
    for it would consume nothing, so every tick would wake the owner again, a full reply each."""
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    detached_task(server, "bg-1", owner)
    fr = DetachedFakeRunner()
    mgr = DetachedManager(server, fr)
    await mgr.tick()                                  # delivers, wakes the idle owner once
    assert len(fr.resumed) == 1
    for m in (owner / "inbox").glob("msg-bg-*.json"):  # …whose resumed leg drains the delivery
        m.unlink()
    inbox.file_message(owner, "for the next fresh run", via="report", name="rep-R1",
                       extra={"report": "R1", "from": "sibling"})
    await mgr.tick()
    await mgr.tick()
    assert len(fr.resumed) == 1                       # nothing a resumed leg would read: no wake


# ---- digest and clean-up --------------------------------------------------------------------


async def test_digest_lists_tasks(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    detached_task(server, "bg-1", owner)
    await DetachedManager(server, DetachedFakeRunner()).tick()
    rows = read_json(owner / "state" / "background.json")
    assert rows and rows[0]["taskid"] == "bg-1" and rows[0]["state"] == "finished"


async def test_gc_removes_aged_delivered_task(tmp_path):
    server = detached_server(tmp_path)
    owner = detached_owner(server)
    task = detached_task(server, "bg-1", owner)
    mgr = DetachedManager(server, DetachedFakeRunner())
    await mgr.tick()                                  # delivers
    # owner drains the message, then the delivered marker ages past the grace window
    for m in (owner / "inbox").glob("msg-bg-*.json"):
        m.unlink()
    old = (task / "delivered.json").stat().st_mtime - 10_000
    os.utime(task / "delivered.json", (old, old))
    await mgr.tick()
    assert not task.exists()                          # gc'd
    assert read_json(owner / "state" / "background.json") == []   # digest emptied
