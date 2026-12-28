"""What the run page reads: the index, one run's detail, its transcript and its plan. A run is shown
from what it recorded, whatever its routine has become since.
"""

from __future__ import annotations

import json

import pytest
import yaml
from starlette.websockets import WebSocketDisconnect

from rsched.engine.loop.runtime import run_routine
from rsched.messages import inbox
from rsched.runs.transcript import EVENT_TYPES, Transcript
from run_builders import mk_run
from scripted_endpoint import finish
from scripted_run import probe, scripted_server

TS = "20260707-070000"
RUN = f"/api/runs/pager:{TS}"


@pytest.fixture
def pager(api_client, make_routine):
    """(client, the dir of the routine `pager`)."""
    return api_client[0], make_routine(slug="pager")


def test_the_index_lists_the_runs_of_one_routine_newest_first(pager, make_routine):
    client, routine_dir = pager
    mk_run(routine_dir, TS, "finished", summary="done " * 80, usage={"in": 10, "out": 4},
           elapsed_s=95, updated="2026-07-07T07:02:00+00:00")
    mk_run(routine_dir, "20260708-070000", "running", turn=2)
    mk_run(make_routine(slug="other"), "20260709-070000", "finished")
    rows = client.get("/api/runs", params={"routine": "pager"}).json()
    assert [row["run_id"] for row in rows] == ["pager:20260708-070000", f"pager:{TS}"]
    assert rows[1] == {"run_id": f"pager:{TS}", "routine": "pager", "ts": TS, "state": "finished",
                       "turn": 3, "summary": ("done " * 80)[:200], "usage": {"in": 10, "out": 4},
                       "elapsed_s": 95, "updated": "2026-07-07T07:02:00+00:00"}
    assert [row["routine"] for row in client.get("/api/runs", params={"limit": 1}).json()] == [
        "other"]


def test_every_run_read_judges_its_query_and_its_run_id(pager):
    """Unjudged, a negative offset reaches a file seek and a routine name is joined onto every
    home, `../` and all."""
    client, routine_dir = pager
    mk_run(routine_dir, TS, "finished", transcript=[{"type": "header"}])
    assert client.get(f"{RUN}/transcript", params={"offset": -1}).status_code == 422
    assert client.get("/api/runs", params={"limit": 0}).status_code == 422
    assert client.get("/api/runs", params={"routine": "../routines/pager"}).status_code == 400
    assert client.get(f"{RUN}/transcript", params={"sub": "../evil"}).status_code == 400
    with pytest.raises(WebSocketDisconnect) as refused, \
            client.websocket_connect(f"{RUN}/events?offset=-1"):
        pass
    assert refused.value.code == 1008                # a socket's validation error
    for read in ("", "/transcript", "/plan"):
        assert client.get(f"/api/runs/pager:20990101-000000{read}").status_code == 404
        assert client.get(f"/api/runs/garbage{read}").status_code == 400


def test_the_transcript_is_paged_by_the_offset_it_hands_out(pager):
    client, routine_dir = pager
    mk_run(routine_dir, TS, "running", transcript=[{"type": "header"}, {"type": "finish"}])
    page = client.get(f"{RUN}/transcript").json()
    assert [event["type"] for event in page["events"]] == ["header", "finish"]
    after = client.get(f"{RUN}/transcript", params={"offset": page["offset"]}).json()
    assert after == {"events": [], "offset": page["offset"]}


def test_every_event_type_is_served_and_a_bad_line_costs_only_itself(pager):
    """The page renders what it is served and passes over what it does not know, so nothing written
    to the file may take the rest down with it."""
    client, routine_dir = pager
    path = mk_run(routine_dir, TS, "finished") / "transcript.jsonl"
    transcript = Transcript(path)
    for kind in EVENT_TYPES:
        transcript.event(kind, {"about": kind})
    transcript.close()
    with path.open("ab") as fh:
        fh.write(b'{"type": "from-a-later-build"}\n{broken\n[1, 2]\n\xff\xfe\n{"type": "finish"}\n'
                 b'{"type": "half-writ')
    page = client.get(f"{RUN}/transcript").json()
    assert [event["type"] for event in page["events"]] == [
        *EVENT_TYPES, "from-a-later-build", "finish"]
    assert [event["payload"] for event in page["events"][:len(EVENT_TYPES)]] == [
        {"about": kind} for kind in EVENT_TYPES]
    assert page["offset"] == path.stat().st_size - len(b'{"type": "half-writ')


def test_a_child_runs_transcript_is_reached_by_its_path_of_numbers(pager):
    client, routine_dir = pager
    run_dir = mk_run(routine_dir, TS, "finished")
    for sub, name in (("sub/1", "child"), ("sub/1/sub/2", "grandchild")):
        (run_dir / sub).mkdir(parents=True)
        (run_dir / sub / "transcript.jsonl").write_text(
            json.dumps({"type": "header", "run_id": name}) + "\n", encoding="utf-8")
    for sub, name in (("1", "child"), ("1/2", "grandchild")):
        page = client.get(f"{RUN}/transcript", params={"sub": sub}).json()
        assert [event["run_id"] for event in page["events"]] == [name]
    assert client.get(RUN).json()["subruns"] == [1]


def test_a_secret_a_command_printed_is_nowhere_in_what_the_run_page_is_served(
        pager, scripted, monkeypatch):
    """The transcript is served as it was written, to the routine token too, so the value has to be
    gone before it is written: the observation, the row and the spilled output are one capture."""
    client, routine_dir = pager
    value = "s3cr3t-value-0123456789"
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {"LEAKY_TOKEN": value})
    config = routine_dir / "routine.yaml"
    raw = yaml.safe_load(config.read_text()) | {"grants": {"secret:LEAKY_TOKEN": True}}
    config.write_text(yaml.safe_dump(raw), encoding="utf-8")
    (routine_dir / "scripts").mkdir(exist_ok=True)
    (routine_dir / "scripts" / "leak.py").write_text(
        '"""leak — print what it was handed.\n\nusage: leak.py\nsecrets: LEAKY_TOKEN\nnet: none\n'
        'calls: (none)\n"""\nimport os\nprint("token is", os.environ["LEAKY_TOKEN"])\n',
        encoding="utf-8")
    scripted([{"say": "Printing it.", "kind": "script", "name": "leak", "args": []}, probe(),
              finish()])
    run_routine(routine_dir, scripted_server(routine_dir), run_ts=TS)
    served = client.get(f"{RUN}/transcript").text + client.get(RUN).text
    assert "[secret LEAKY_TOKEN redacted]" in served
    assert value not in served


def test_the_plan_is_the_file_the_run_maintains_in_its_routine(pager):
    client, routine_dir = pager
    mk_run(routine_dir, TS, "running")
    assert client.get(f"{RUN}/plan").json() == {"plan": ""}
    (routine_dir / "state").mkdir(exist_ok=True)
    (routine_dir / "state" / "plan.md").write_text("1. [x] gather\n2. [ ] act\n", encoding="utf-8")
    assert client.get(f"{RUN}/plan").json() == {"plan": "1. [x] gather\n2. [ ] act"}


def test_the_detail_shows_what_the_run_recorded_about_itself(pager):
    """Read from the run's own status: the routine's live files may have changed since."""
    client, routine_dir = pager
    status = mk_run(routine_dir, TS, "finished") / "status.json"
    empty = client.get(RUN).json()
    assert (empty["accounting"], empty["brief"], empty["goals"]) == ([], "", [])
    recorded = {"accounting": ["d1 met: published", "g1 distance: the review"],
                "brief": "only Q3", "goals": [{"id": "g1"}], "model": "its-own"}
    status.write_text(json.dumps(json.loads(status.read_text()) | recorded), encoding="utf-8")
    detail = client.get(RUN).json()
    assert {key: detail[key] for key in recorded} == recorded


def test_a_run_that_has_named_no_model_yet_shows_the_configured_one(pager):
    """The page's switch would otherwise show the catalog's first entry as the live setting."""
    client, routine_dir = pager
    config = routine_dir / "routine.yaml"
    raw = yaml.safe_load(config.read_text())
    config.write_text(yaml.safe_dump(raw | {"models": {"main": "configured"}}), encoding="utf-8")
    mk_run(routine_dir, TS, "queued")
    assert client.get(RUN).json()["model"] == "configured"


def test_a_message_no_run_has_read_is_listed_on_the_newest_run_alone(pager):
    """A run held inside one step reads nothing, and an aborted one leaves the message to the next:
    either way the page must say that it still waits. What a machine filed is not the person's."""
    client, routine_dir = pager
    mk_run(routine_dir, TS, "finished")
    mk_run(routine_dir, "20260708-070000", "running")
    newest = "/api/runs/pager:20260708-070000"
    client.post(f"{newest}/inject", data={"text": "please upload it too"})
    inbox.file_message(routine_dir, "REPORT R9", via="report")
    [waiting] = client.get(f"{newest}/unread").json()["unread"]
    assert waiting["text"] == "please upload it too" and waiting["ts"]
    assert client.get(f"{RUN}/unread").json() == {"unread": []}
    inbox.drain_messages(routine_dir, routine_dir / "consumed")
    assert client.get(f"{newest}/unread").json() == {"unread": []}
