"""Saying more to a run, and continuing one that has ended: inject, converse, resume, rewind. A click that
starts nothing also changes nothing, and what unlocks one leg never reaches another.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.core.paths import read_json
from rsched.permissions.admin import ADMIN_HEADER, ADMIN_MARKER, ADMIN_TOKEN_ENV
from rsched.runs.revise import REVISE_MARKER
from rsched.runs.rewind import rewind_transcript
from rsched.runs.transcript import read_events
from run_builders import mk_run

TS = "20260710-160000"
RUN = f"/api/runs/talker:{TS}"
BROKEN = f"/api/runs/broken:{TS}"

#: A run of three turns, ended by its third.
EVENTS = [
    {"type": "header", "run_id": f"talker:{TS}"},
    {"type": "assistant_action", "turn": 1, "payload": {"say": "a", "kind": "util"}},
    {"type": "observation", "turn": 1, "payload": {"kind": "util", "out": "o1"}},
    {"type": "assistant_action", "turn": 2, "payload": {"say": "b", "kind": "read_file"}},
    {"type": "observation", "turn": 2, "payload": {"kind": "read_file", "out": "o2"}},
    {"type": "assistant_action", "turn": 3, "payload": {"say": "c", "kind": "finish"}},
    {"type": "finish", "payload": {"status": "failed", "summary": "died"}}]


@pytest.fixture
def talker(api_client, make_routine, monkeypatch):
    """(client, the routine dir, the resumes asked for); the runner records and starts nothing."""
    client, _ = api_client
    resumed: list[tuple[str, str, str]] = []

    async def resume(cfg, ts, *, reason="resume"):
        resumed.append((cfg.slug, ts, reason))
        return f"{cfg.slug}:{ts}"

    monkeypatch.setattr(client.app.state.runner, "resume", resume)
    return client, make_routine(slug="talker"), resumed


@pytest.fixture
def broken(api_client, make_routine):
    """(client, routine dir, run dir) of an ended run whose routine.yaml no longer parses."""
    client, _ = api_client
    routine_dir = make_routine(slug="broken")
    run_dir = mk_run(routine_dir, TS, "failed", transcript=EVENTS)
    (routine_dir / "routine.yaml").write_text("name: [unclosed\n", encoding="utf-8")
    return client, routine_dir, run_dir


def _inbox(routine_dir) -> list[dict]:
    return [read_json(p) for p in sorted((routine_dir / "inbox").glob("msg-*.json"))]


def _turns(run_dir) -> list[int]:
    events, _ = read_events(run_dir / "transcript.jsonl")
    return [event["turn"] for event in events if event["type"] == "assistant_action"]


# ---- a message ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("state", "act", "delivery", "resumes"), [
    ("running", "inject", "mid-run", []),
    ("running", "converse", "mid-run", []),
    ("finished", "inject", "next-run", []),
    ("finished", "converse", "resumed", [("talker", TS, "converse")])])
def test_a_message_lands_in_the_inbox_and_only_converse_resumes_an_ended_run(
        talker, state, act, delivery, resumes):
    client, routine_dir, resumed = talker
    mk_run(routine_dir, TS, state)
    r = client.post(f"{RUN}/{act}", data={"text": "look at\r\nthe moon"})
    assert r.status_code == 200 and r.json()["delivery"] == delivery
    assert [msg["text"] for msg in _inbox(routine_dir)] == ["look at\nthe moon"]
    assert resumed == resumes
    assert client.post(f"{RUN}/{act}", data={"text": "  "}).status_code == 400
    assert len(_inbox(routine_dir)) == 1


def test_files_sent_with_a_message_lie_where_the_run_can_open_them(talker):
    """The message records them relative to the routine's dir, the directory the run works in."""
    client, routine_dir, _ = talker
    mk_run(routine_dir, TS, "running")
    sent = {"shot.png": b"\x89PNG fake", "notes.txt": b"hello"}
    r = client.post(f"{RUN}/inject", data={"text": "look at this"},
                    files=[("files", (name, content)) for name, content in sent.items()])
    assert r.status_code == 200
    (msg,) = _inbox(routine_dir)
    assert [(routine_dir / rel).read_bytes() for rel in msg["attachments"]] == list(sent.values())
    assert all(rel.startswith("attachments/") and rel in msg["text"] for rel in msg["attachments"])
    assert msg["text"].startswith("look at this") and "[attached files" in msg["text"]


def test_a_recipe_edit_unlocks_the_resumed_leg_and_a_live_run_never(talker):
    client, routine_dir, resumed = talker
    run_dir = mk_run(routine_dir, TS, "running")
    message = {"text": "tighten the report stage", "recipe_edit": "1"}
    assert client.post(f"{RUN}/converse", data=message).status_code == 409
    assert _inbox(routine_dir) == [] and not (run_dir / REVISE_MARKER).exists()
    mk_run(routine_dir, TS, "finished")
    assert client.post(f"{RUN}/converse", data=message).json()["delivery"] == "resumed"
    assert resumed == [("talker", TS, "converse")]
    assert read_json(run_dir / REVISE_MARKER)["instruction"] == "tighten the report stage"
    assert [msg["text"] for msg in _inbox(routine_dir)] == ["tighten the report stage"]


@pytest.mark.parametrize("failure", ["refused", "raised"])
def test_a_converse_that_does_not_resume_leaves_no_unlock_behind(talker, monkeypatch, failure):
    """Both markers unlock the next leg of the run dir, whatever starts it: left behind, a plain
    message would get the full toolset or recipe editing without presenting for it."""
    client, routine_dir, _ = talker
    run_dir = mk_run(routine_dir, TS, "finished")
    monkeypatch.setenv(ADMIN_TOKEN_ENV, "admin-secret")
    runner = client.app.state.runner
    monkeypatch.setattr(runner, "resume", type(runner).resume.__get__(runner))
    real, armed = runner.resume_terminal, []

    async def resume_terminal(cfg, ts=None, *, reason="resume"):
        armed.append([(run_dir / marker).exists() for marker in (ADMIN_MARKER, REVISE_MARKER)])
        if failure == "raised":
            raise OSError("no space left on device")
        return await real(cfg, ts, reason=reason)

    def converse():
        return client.post(f"{RUN}/converse", headers={ADMIN_HEADER: "admin-secret"},
                           data={"text": "rewrite the gather stage", "recipe_edit": "1"})

    monkeypatch.setattr(runner, "resume_terminal", resume_terminal)
    if failure == "raised":
        with pytest.raises(OSError, match="no space"):
            converse()
    else:
        monkeypatch.setitem(runner.active, ("routines", "talker"),
                            SimpleNamespace(run_id="talker:20260709-140000"))
        r = converse()
        assert r.status_code == 409 and "another run of talker" in r.json()["detail"]
    assert armed == [[True, True]]
    assert not (run_dir / ADMIN_MARKER).exists() and not (run_dir / REVISE_MARKER).exists()


def test_a_converse_during_the_drain_is_refused_and_says_the_message_was_not_saved(talker):
    """Nothing drives an ended run's inbox after the restart, so a filed message would strand."""
    client, routine_dir, resumed = talker
    mk_run(routine_dir, TS, "finished")
    client.app.state.runner.draining = True
    r = client.post(f"{RUN}/converse", data={"text": "go on"})
    assert r.status_code == 503 and "NOT saved" in r.json()["detail"]
    assert (_inbox(routine_dir), resumed) == ([], [])


# ---- resume and rewind -------------------------------------------------------------------------


def test_only_an_ended_run_is_resumed_or_rewound(talker):
    client, routine_dir, resumed = talker
    run_dir = mk_run(routine_dir, TS, "running", transcript=EVENTS)
    assert client.post(f"{RUN}/resume-run").status_code == 409
    assert client.post(f"{RUN}/rewind", json={"turn": 1}).status_code == 409
    assert resumed == [] and _turns(run_dir) == [1, 2, 3]
    mk_run(routine_dir, TS, "failed")
    assert client.post(f"{RUN}/resume-run").json() == {"ok": True, "run_id": f"talker:{TS}"}
    assert resumed == [("talker", TS, "user")]


def test_a_rewind_cuts_the_transcript_after_its_turn_and_resumes(talker):
    client, routine_dir, resumed = talker
    run_dir = mk_run(routine_dir, TS, "failed", transcript=EVENTS[:5])
    for turn in (99, 2):                          # no such turn; nothing after the last one
        assert client.post(f"{RUN}/rewind", json={"turn": turn}).status_code == 400
    assert resumed == [] and _turns(run_dir) == [1, 2]
    body = client.post(f"{RUN}/rewind", json={"turn": 1}).json()
    assert body["ok"] and body["kept_through_turn"] == 1 and body["dropped_events"] == 2
    assert _turns(run_dir) == [1]
    assert resumed == [("talker", TS, "user")]


def test_a_rewind_archives_what_it_cuts(tmp_path):
    """The turn's observation stays with its action; nothing is destroyed."""
    run_dir = mk_run(tmp_path / "talker", TS, "failed", transcript=EVENTS)
    info = rewind_transcript(run_dir, keep_through_turn=1)
    kept, _ = read_events(run_dir / "transcript.jsonl")
    archived, _ = read_events(run_dir / info["archive"])
    assert (kept, archived) == (EVENTS[:3], EVENTS[3:])
    assert (info["kept_events"], info["dropped_events"]) == (3, 4)
    assert rewind_transcript(run_dir, keep_through_turn=1) is None
    assert rewind_transcript(run_dir, keep_through_turn=99) is None


@pytest.mark.parametrize(("act", "sent"), [
    ("converse", {"data": {"text": "go on"}}), ("rewind", {"json": {"turn": 1}}),
    ("resume-run", {})])
def test_a_run_that_cannot_have_its_isolation_is_left_as_it_is(api_client, make_routine, act,
                                                               sent):
    """Refused before the message is filed and before the transcript is cut."""
    client, _ = api_client
    routine_dir = make_routine(slug="talker")
    run_dir = mk_run(routine_dir, TS, "failed", transcript=EVENTS)
    assert client.patch("/api/routines/talker", json={"isolation": "vm"}).status_code == 200
    r = client.post(f"{RUN}/{act}", **sent)
    assert r.status_code == 409 and "`isolation: vm`" in r.json()["detail"]
    assert _inbox(routine_dir) == [] and _turns(run_dir) == [1, 2, 3]
    assert client.get("/api/routines/talker").json()["isolation"] == "vm"
    assert any("`isolation: vm`" in p
               for p in client.get("/api/routines/talker").json()["problems"])


# ---- a routine whose config is gone ------------------------------------------------------------


def test_a_rewind_that_cannot_resume_cuts_nothing(broken):
    client, _, run_dir = broken
    transcript = run_dir / "transcript.jsonl"
    before = transcript.read_bytes()
    assert client.post(f"{BROKEN}/rewind", json={"turn": 1}).status_code == 404
    assert transcript.read_bytes() == before


def test_a_converse_that_cannot_resume_files_no_message(broken):
    """The error reads as "not sent", so a message left in the inbox would double on a resend."""
    client, routine_dir, _ = broken
    assert client.post(f"{BROKEN}/converse", data={"text": "go on"}).status_code == 404
    assert not list((routine_dir / "inbox").glob("msg-*.json"))
