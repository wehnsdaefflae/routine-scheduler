"""A conversation's detached tasks over the API: launched, listed, cancelled, read, and torn down
with their owner."""

from __future__ import annotations

import pytest
import yaml

from decision_builders import quiet_runner_client
from rsched.core.paths import atomic_write_json
from servers import seeded_server

TS = "20260712-130000"


@pytest.fixture
def server(tmp_path):
    """Tmp homes over a copy of the real library seed."""
    return seeded_server(tmp_path)


@pytest.fixture
def client(server):
    with quiet_runner_client(server) as c:
        yield c, server


def _bg_task(server, taskid, owner_slug, *, state="running", pid=999999, delivered=False):
    """A detached task dir owned by `owner_slug`, with a dead pid by default."""
    d = server.background_home / taskid
    (d / "state").mkdir(parents=True, exist_ok=True)
    (d / "routine.yaml").write_text(yaml.safe_dump({
        "slug": taskid, "name": "scrape", "enabled": True,
        "schedule": {"cron": "", "tz": "Europe/Berlin"},
        "workflow": {"library_slug": "general-task", "library_commit": ""},
        "owner": {"slug": owner_slug, "dir": str(server.conversations_home / owner_slug)},
    }))
    rd = d / "runs" / TS
    rd.mkdir(parents=True)
    atomic_write_json(rd / "status.json", {"run_id": f"{taskid}:{TS}", "state": state, "pid": pid})
    (rd / "result.md").write_text("scrape done")
    if delivered:
        atomic_write_json(d / "delivered.json", {"ts": "t", "state": state, "owner": owner_slug})
    return d


def _conversation(c):
    return c.post("/api/conversations", data={"text": "t"}).json()["slug"]


def test_launch_background_writes_request(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    r = c.post(f"/api/conversations/{slug}/background",
               data={"prompt": "scrape 200 pages", "workflow": "general-task", "label": "scrape"})
    assert r.status_code == 200, r.text
    taskid = r.json()["taskid"]
    req = server.background_home / ".requests" / f"{taskid}.json"
    body = yaml.safe_load(req.read_text())   # json is valid yaml
    assert body["owner"] == {"slug": slug, "dir": str(server.conversations_home / slug)}
    assert body["prompt"] == "scrape 200 pages" and body["workflow"] == "general-task"
    assert c.post(f"/api/conversations/{slug}/background", data={"prompt": "  "}).status_code == 400


def test_list_background(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    _bg_task(server, f"bg-{slug}-aaaa", slug)
    _bg_task(server, "bg-other-bbbb", "someone-else")   # not owned by this conversation
    items = c.get(f"/api/conversations/{slug}/background").json()
    assert [i["taskid"] for i in items] == [f"bg-{slug}-aaaa"]
    assert items[0]["state"] == "running" and items[0]["label"] == "scrape"


def test_cancel_background(client, monkeypatch):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    _bg_task(server, f"bg-{slug}-cccc", slug)
    aborted = []

    async def fake_abort(run_id, home, *, await_grace=True):
        aborted.append((run_id, home, await_grace))
        return True

    c.app.state.runner.abort = fake_abort
    r = c.post(f"/api/conversations/{slug}/background/bg-{slug}-cccc/cancel")
    assert r.status_code == 200 and r.json()["cancelled"] is True
    # a click waits for the signal, never for the kill grace that follows it
    assert aborted == [(f"bg-{slug}-cccc:20260712-130000", "background", False)]
    # a task the conversation does not own → 404
    _bg_task(server, "bg-foreign-dddd", "other-conv")
    assert c.post(f"/api/conversations/{slug}/background/bg-foreign-dddd/cancel").status_code == 404
    assert c.post(f"/api/conversations/{slug}/background/nope/cancel").status_code == 404


def test_background_run_resolves_on_runs_endpoint(client):
    """The rail reads a detached run's tree through the generic run routes, so they search the
    background home too."""
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    task = _bg_task(server, f"bg-{slug}-ffff", slug)
    (task / "runs" / "20260712-130000" / "transcript.jsonl").write_text("")
    rid = f"bg-{slug}-ffff:20260712-130000"
    assert c.get(f"/api/runs/{rid}").status_code == 200
    assert c.get(f"/api/runs/{rid}/tree").status_code == 200
    # the conversation detail carries its background list for the rail's first paint
    detail = c.get(f"/api/conversations/{slug}").json()
    assert [t["taskid"] for t in detail["background"]] == [f"bg-{slug}-ffff"]


def test_delete_conversation_tears_down_background(client):
    c, server = client
    slug = c.post("/api/conversations", data={"text": "t"}).json()["slug"]
    conv_dir = server.conversations_home / slug
    ts = "20260712-120000"
    atomic_write_json(conv_dir / "runs" / ts / "status.json",   # finish the reply so delete isn't 409
                      {"run_id": f"{slug}:{ts}", "state": "finished", "turn": 1})
    task = _bg_task(server, f"bg-{slug}-eeee", slug)   # dead pid → abort falls through, then rmtree
    assert c.delete(f"/api/conversations/{slug}").status_code == 200
    assert not task.exists() and not conv_dir.exists()


def test_a_live_row_carries_the_run_ts_the_rail_counts_elapsed_time_from(client):
    """The task's run dir is not the conversation's, so the rail has no other source for the
    start."""
    c, server = client
    slug = _conversation(c)
    taskid = f"bg-{slug}-aaaa"
    _bg_task(server, taskid, slug)
    row = c.get(f"/api/conversations/{slug}/background").json()[0]
    assert row["started"] == TS
    assert row["run_id"] == f"{taskid}:{TS}"


def test_a_delivered_row_names_the_files_that_landed_in_the_conversation(client):
    """The paths are relative to the CONVERSATION dir, as the artifacts panel addresses a file,
    so the rail can link each one."""
    c, server = client
    slug = _conversation(c)
    taskid = f"bg-{slug}-bbbb"
    _bg_task(server, taskid, slug, state="finished", delivered=True)
    landed = server.conversations_home / slug / "artifacts" / f"from-bg-{taskid}"
    landed.mkdir(parents=True)
    (landed / "report.md").write_text("done", encoding="utf-8")
    (landed / "notes.txt").write_text("more", encoding="utf-8")

    row = c.get(f"/api/conversations/{slug}/background").json()[0]
    assert row["delivered"] is True
    assert row["files"] == [f"artifacts/from-bg-{taskid}/notes.txt",
                            f"artifacts/from-bg-{taskid}/report.md"]


def test_an_undelivered_task_lists_no_files_even_when_some_are_there(client):
    """Files there before the delivery marker have not reached the conversation, and linking them
    would say they had."""
    c, server = client
    slug = _conversation(c)
    taskid = f"bg-{slug}-cccc"
    _bg_task(server, taskid, slug, state="finished")
    landed = server.conversations_home / slug / "artifacts" / f"from-bg-{taskid}"
    landed.mkdir(parents=True)
    (landed / "half.md").write_text("partial", encoding="utf-8")

    row = c.get(f"/api/conversations/{slug}/background").json()[0]
    assert row["delivered"] is False and row["files"] == []


def test_a_just_launched_task_is_a_row_before_the_manager_has_made_its_dir(client):
    """Intake is a daemon tick away. Until then the task exists only as its request file, and a
    rail without it reads as a control that did nothing."""
    c, server = client
    slug = _conversation(c)
    r = c.post(f"/api/conversations/{slug}/background",
               data={"prompt": "scrape 200 pages", "label": "scrape the archive"})
    taskid = r.json()["taskid"]
    assert not (server.background_home / taskid).exists()

    rows = c.get(f"/api/conversations/{slug}/background").json()
    assert [row["taskid"] for row in rows] == [taskid]
    assert rows[0]["state"] == "queued" and rows[0]["label"] == "scrape the archive"
    assert rows[0]["run_id"] == "" and rows[0]["files"] == []


def test_a_pending_task_of_another_conversation_is_not_this_ones_row(client):
    """The requests directory is shared by every conversation, so the owner on each request is
    what partitions it — exactly as the task dirs' `owner.slug` does."""
    c, _server = client
    mine, theirs = _conversation(c), _conversation(c)
    c.post(f"/api/conversations/{theirs}/background", data={"prompt": "not mine"})
    assert c.get(f"/api/conversations/{mine}/background").json() == []
    assert len(c.get(f"/api/conversations/{theirs}/background").json()) == 1


def test_a_queued_task_can_be_cancelled_before_the_manager_takes_it_up(client):
    """The rail offers its cancel on a `queued` row, and a global pause holds intake for as long
    as it lasts — so the request itself has to be withdrawable, by its owner alone."""
    c, server = client
    mine, theirs = _conversation(c), _conversation(c)
    taskid = c.post(f"/api/conversations/{mine}/background",
                    data={"prompt": "scrape"}).json()["taskid"]
    request = server.background_home / ".requests" / f"{taskid}.json"

    assert c.post(f"/api/conversations/{theirs}/background/{taskid}/cancel").status_code == 404
    assert request.exists()

    r = c.post(f"/api/conversations/{mine}/background/{taskid}/cancel")
    assert r.status_code == 200 and r.json()["cancelled"] is True, r.text
    assert not request.exists()
    assert c.get(f"/api/conversations/{mine}/background").json() == []


def test_a_request_the_manager_is_already_making_is_not_reported_cancelled(client):
    """Once the task's dir exists the manager is past reading the request, so removing the file
    would stop nothing."""
    c, server = client
    slug = _conversation(c)
    taskid = c.post(f"/api/conversations/{slug}/background",
                    data={"prompt": "scrape"}).json()["taskid"]
    (server.background_home / taskid).mkdir()
    assert c.post(f"/api/conversations/{slug}/background/{taskid}/cancel").status_code == 404
    assert (server.background_home / ".requests" / f"{taskid}.json").exists()
