"""Live streams: the tail of one run and the bus of the whole instance as generators, the pump that
puts either on a socket, and the two endpoints with the single-use ticket that admits a socket,
since the WebSocket API sends no headers. Every close leaves a trace row saying what ended it.
"""

from __future__ import annotations

import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from helpers import tmp_server
from rsched.core.paths import atomic_write_json
from rsched.daemon.events import EventBus
from rsched.web.live import streams
from run_builders import mk_run
from web_doubles import trace_rows

TS = "20260710-120000"


def _append_line(path, obj):
    # sync helper: keeps blocking file IO out of the async test bodies (ASYNC230)
    with path.open("a") as fh:
        fh.write(json.dumps(obj) + "\n")


def _mk_run(routines, slug, ts, state):
    return mk_run(routines / slug, ts, state, turn=1, transcript=[
        {"type": "header", "run_id": f"{slug}:{ts}"},
        {"ts": "t", "type": "assistant_action", "turn": 1,
         "payload": {"say": "s", "kind": "util", "name": "gu-list"}}])


def _label(item: dict) -> tuple:
    data = item["data"]
    return item["event"], data.get("type") or data.get("state")


# ---- the generators -------------------------------------------------------------------------------


async def test_run_stream_tails_appends_then_ends(tmp_path, monkeypatch):
    """What is there, then what is appended meanwhile, a state per change and exactly one end."""
    monkeypatch.setattr(streams, "POLL_S", 0.01)
    run_dir = _mk_run(tmp_path, "apir", TS, "running")
    gen = streams.run_stream(run_dir)
    first = [await asyncio.wait_for(anext(gen), 10) for _ in range(3)]
    assert [_label(i) for i in first] == [("transcript", "header"),
                                          ("transcript", "assistant_action"),
                                          ("state", "running")]
    # append while the stream is live — the tail must deliver it before ending
    _append_line(run_dir / "transcript.jsonl",
                 {"ts": "t", "type": "finish", "turn": 2, "payload": {"status": "ok"}})
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"apir:{TS}", "state": "finished", "turn": 2})
    rest = []
    while True:
        try:
            rest.append(await asyncio.wait_for(anext(gen), 10))
        except StopAsyncIteration:
            break
    labels = [_label(i) for i in rest]
    assert ("transcript", "finish") in labels
    assert ("state", "finished") in labels
    assert labels[-1] == ("end", "finished") and labels.count(("end", "finished")) == 1


async def test_run_stream_emits_state_event_on_phase_change(tmp_path, monkeypatch):
    """The page's phase graph moves on it."""
    monkeypatch.setattr(streams, "POLL_S", 0.01)
    run_dir = _mk_run(tmp_path, "apir", TS, "running")
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"apir:{TS}", "state": "running", "phase": "orient"})
    gen = streams.run_stream(run_dir)
    first = [await asyncio.wait_for(anext(gen), 10) for _ in range(3)]
    assert first[-1]["event"] == "state" and first[-1]["data"]["phase"] == "orient"
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"apir:{TS}", "state": "running", "phase": "measure"})
    nxt = await asyncio.wait_for(anext(gen), 10)
    assert nxt["event"] == "state" and nxt["data"]["phase"] == "measure"
    await gen.aclose()


async def test_run_stream_emits_state_event_on_new_question_same_state(tmp_path, monkeypatch):
    """The page's question form is drawn anew only on a state event, so a run that asks its next
    question within the same phase would leave the answered one standing."""
    monkeypatch.setattr(streams, "POLL_S", 0.01)
    run_dir = _mk_run(tmp_path, "apir", TS, "waiting_user")
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"apir:{TS}", "state": "waiting_user", "phase": "clarify",
                       "question": {"qid": "q-a", "question": "First?"}})
    gen = streams.run_stream(run_dir)
    first = [await asyncio.wait_for(anext(gen), 10) for _ in range(3)]
    assert first[-1]["event"] == "state"
    assert first[-1]["data"]["question"]["qid"] == "q-a"
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"apir:{TS}", "state": "waiting_user", "phase": "clarify",
                       "question": {"qid": "q-b", "question": "Second?"}})
    nxt = await asyncio.wait_for(anext(gen), 10)
    assert nxt["event"] == "state" and nxt["data"]["question"]["qid"] == "q-b"
    await gen.aclose()


async def test_run_stream_start_offset_skips_replay(tmp_path, monkeypatch):
    """A reconnecting client passes its offset and gets only what it has not seen."""
    monkeypatch.setattr(streams, "POLL_S", 0.01)
    run_dir = _mk_run(tmp_path, "apir", TS, "finished")
    header_len = len((run_dir / "transcript.jsonl").read_bytes().splitlines(keepends=True)[0])
    events = [item async for item in streams.run_stream(run_dir, start_offset=header_len)]
    kinds = [_label(i) for i in events]
    assert ("transcript", "header") not in kinds          # already seen before reconnect
    assert ("transcript", "assistant_action") in kinds
    assert kinds[-1] == ("end", "finished")


async def test_bus_stream_delivers_published_events():
    bus = EventBus()
    gen = streams.bus_stream(bus)
    task = asyncio.ensure_future(anext(gen))
    await asyncio.sleep(0)                      # let the generator subscribe
    bus.publish({"event": "run_started", "run_id": f"apir:{TS}"})
    item = await asyncio.wait_for(task, 10)
    assert item == {"event": "bus", "data": {"event": "run_started", "run_id": f"apir:{TS}"}}
    await gen.aclose()
    assert not bus._subscribers                 # closing the stream unsubscribes


async def test_a_publish_from_a_worker_thread_wakes_the_subscriber_at_once(monkeypatch):
    """Sync routes publish from worker threads. A plain put from there would not wake the loop, and
    the event would wait for whatever wakes it next: here, only the timeout."""
    bus = EventBus()
    with bus.subscribe() as q:
        waiter = asyncio.ensure_future(q.get())
        loop = asyncio.get_running_loop()
        asleep = threading.Event()
        select = loop._selector.select

        def watched(wait_s=None):
            if wait_s is None or wait_s > 1:   # nothing is ready: the loop is about to sleep
                asleep.set()
            return select(wait_s)

        def publish() -> None:
            assert asleep.wait(10)
            bus.publish({"event": "question_answered"})

        monkeypatch.setattr(loop._selector, "select", watched)
        thread = threading.Thread(target=publish)
        thread.start()
        started = loop.time()
        assert await asyncio.wait_for(waiter, 30) == {"event": "question_answered"}
        assert loop.time() - started < 15
        thread.join()


# ---- the pump -------------------------------------------------------------------------------------


class _Socket:
    """The three calls `pump` makes on a WebSocket, recorded. `leave()` is the browser going."""

    def __init__(self) -> None:
        self.sent = asyncio.Event()
        self.frames: list[dict] = []
        self.closed: int | None = None
        self._gone = asyncio.Event()

    async def send_text(self, text: str) -> None:
        self.frames.append(json.loads(text))
        self.sent.set()

    async def receive(self) -> dict:
        await self._gone.wait()
        return {"type": "websocket.disconnect", "code": 1001}

    async def close(self, code: int = 1000) -> None:
        self.closed = code

    def leave(self) -> None:
        self._gone.set()


async def test_pump_sends_each_item_as_one_frame_and_closes_when_the_stream_ends():
    async def two():
        yield {"event": "transcript", "data": {"type": "header"}}
        yield {"event": "end", "data": {"state": "finished"}}

    ws = _Socket()
    await asyncio.wait_for(streams.pump(ws, two()), 10)
    assert ws.frames == [{"event": "transcript", "data": {"type": "header"}},
                         {"event": "end", "data": {"state": "finished"}}]
    assert ws.closed == 1000


async def test_pump_pings_an_idle_socket(monkeypatch):
    """A run parked on a question is silent for hours; the ping is what lets the console tell a quiet
    stream from a dead one (`static/data/live-stream.js` STALE_MS)."""
    monkeypatch.setattr(streams, "KEEPALIVE_S", 0.01)
    ws = _Socket()
    task = asyncio.ensure_future(streams.pump(ws, streams.bus_stream(EventBus())))
    await asyncio.wait_for(ws.sent.wait(), 10)
    assert ws.frames[0] == {"event": "ping"}
    ws.leave()
    await asyncio.wait_for(task, 10)


async def test_a_departed_peer_ends_the_stream_and_releases_its_subscription():
    """At once, not at garbage collection: a subscription nobody reads keeps filling its queue."""
    bus = EventBus()
    ws = _Socket()
    task = asyncio.ensure_future(streams.pump(ws, streams.bus_stream(bus)))
    while not ws.frames:
        bus.publish({"event": "run_started"})
        await asyncio.sleep(0)
    assert bus._subscribers
    ws.leave()
    await asyncio.wait_for(task, 10)
    assert not bus._subscribers
    assert ws.closed is None                    # nobody is left to receive a close


async def test_a_failed_stream_closes_1011():
    async def broken():
        yield {"event": "transcript", "data": {}}
        raise RuntimeError("disk gone")

    ws = _Socket()
    await asyncio.wait_for(streams.pump(ws, broken()), 10)
    assert ws.closed == 1011


async def test_every_close_of_a_runs_tail_leaves_a_trace_row_with_its_cause(tmp_path, monkeypatch):
    """The browser traces its reconnects; only the server can say whether the run had ended or the
    transport was torn down mid-stream."""
    monkeypatch.setattr(streams, "POLL_S", 0.01)
    server = tmp_server(tmp_path)
    ended = _mk_run(server.routines_home, "ended", TS, "finished")
    live = _mk_run(server.routines_home, "live", TS, "running")
    assert [item async for item in streams.traced_run_stream(ended, 0, server)][-1]["event"] == "end"
    tail = streams.traced_run_stream(live, 0, server)
    for _ in range(3):                          # the two transcript lines and the state
        await asyncio.wait_for(anext(tail), 10)
    parked = asyncio.ensure_future(anext(tail))
    await asyncio.sleep(0.03)
    parked.cancel()
    with pytest.raises(asyncio.CancelledError):
        await parked
    await tail.aclose()
    rows = trace_rows(server, kind="stream-close")
    assert [(row["target"], row["view"]) for row in rows] == [
        (f"ended:{TS}", "server"), (f"live:{TS}", "server")]
    assert rows[0]["detail"].startswith("end after") and "2 events" in rows[0]["detail"]
    assert rows[1]["detail"].startswith("cancelled after") and "2 events" in rows[1]["detail"]


# ---- the endpoints --------------------------------------------------------------------------------


@pytest.fixture
def client(api_client, make_routine, monkeypatch):
    monkeypatch.setattr(streams, "POLL_S", 0.01)
    make_routine(slug="apir")
    return api_client


def _ticket(c) -> str:
    return c.post("/api/stream-ticket").json()["ticket"]


def _frames_until_close(ws) -> tuple[list[dict], int]:
    frames = []
    while True:
        try:
            frames.append(ws.receive_json())
        except WebSocketDisconnect as exc:
            return frames, exc.code


def test_run_events_socket_frame_contract(client):
    c, tmp = client
    _mk_run(tmp / "routines", "apir", TS, "finished")
    with c.websocket_connect(f"/api/runs/apir:{TS}/events?ticket={_ticket(c)}") as ws:
        frames, code = _frames_until_close(ws)
    assert (frames[0]["event"], frames[0]["data"]["type"]) == ("transcript", "header")
    assert ("transcript", "assistant_action") in [(f["event"], f["data"].get("type"))
                                                  for f in frames]
    assert ("state", "finished") in [(f["event"], f["data"].get("state")) for f in frames]
    assert frames[-1] == {"event": "end", "data": {"state": "finished"}}
    assert code == 1000


def test_a_socket_needs_a_ticket_and_a_ticket_opens_one_socket(client, monkeypatch):
    """A ticket rides the URL, so one that leaked must not open anything a second time."""
    c, _ = client

    async def one_bus_event(bus):
        yield streams._event("bus", {"event": "run_started", "run_id": f"apir:{TS}"})

    monkeypatch.setattr(streams, "bus_stream", one_bus_event)
    bare = TestClient(c.app)                    # no Authorization header

    def refused(url: str) -> int:
        with bare.websocket_connect(url) as ws:
            return _frames_until_close(ws)[1]

    assert refused("/api/events") == streams.CLOSE_UNAUTHORIZED
    assert refused("/api/events?ticket=bogus") == streams.CLOSE_UNAUTHORIZED
    ticket = _ticket(c)
    with bare.websocket_connect(f"/api/events?ticket={ticket}") as ws:
        frames, code = _frames_until_close(ws)
    assert frames == [{"event": "bus",
                       "data": {"event": "run_started", "run_id": f"apir:{TS}"}}]
    assert code == 1000
    assert refused(f"/api/events?ticket={ticket}") == streams.CLOSE_UNAUTHORIZED   # spent
    stale = _ticket(c)
    c.app.state.stream_tickets[stale] = 0.0     # fast-forward: long expired
    assert refused(f"/api/events?ticket={stale}") == streams.CLOSE_UNAUTHORIZED


def test_an_unknown_run_closes_gone_only_after_admission(client):
    """Without a ticket the caller cannot even learn that the run is missing."""
    c, _ = client
    url = "/api/runs/ghost:00000000-000000/events"
    with c.websocket_connect(url) as ws:
        assert _frames_until_close(ws)[1] == streams.CLOSE_UNAUTHORIZED
    with c.websocket_connect(f"{url}?ticket={_ticket(c)}") as ws:
        assert _frames_until_close(ws)[1] == streams.CLOSE_GONE
