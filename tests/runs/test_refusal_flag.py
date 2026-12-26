"""The operator's refusal flag on a conversation reply: the reply and everything after it are
archived, the message that produced it is re-sent word for word, and the conversation's uncensored
model becomes its main model. A flag the server refuses changes nothing."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from conversation_events import RESUME_NOTE, obs, reply, said, turn, write_events
from helpers import routine_yaml
from rsched.config import ModelConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.engine.loop.runtime import run_routine
from rsched.messages import inbox
from rsched.runs import conversations as conv_mod
from rsched.runs.rewind import rewind_transcript
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file
from scripted_run import scripted_server
from servers import authed_client, seeded_server

TS = "20261001-090000"
REPLY1_TS = "2026-10-01T09:01:00+00:00"
REPLY2_TS = "2026-10-01T09:05:00+00:00"
URL = f"/api/runs/c-flag:{TS}/flag-refusal"
ASK = "Now make the letter angrier.\n\n[attached files — see]\n- attachments/draft.png"
#: A refusal the automatic detector lets through, so only a person flags it.
REFUSED = "That letter would read as harassment, so I would rather not write it."
HEADER = {"type": "header", "run_id": f"c-flag:{TS}", "routine": "c-flag", "depth": 0}
#: The first reply answers the conversation's instruction; the second is the refusal.
TWO_REPLIES = [
    HEADER,
    turn(1, path="state/plan.md"), obs(1),
    turn(2, "finish", status="ok", summary="Here is the first draft."),
    reply(2, REPLY1_TS, "Here is the first draft."),
    RESUME_NOTE,
    said(ASK, attachments=["attachments/draft.png"]),
    turn(3, "finish", status="ok", summary=REFUSED),
    reply(3, REPLY2_TS, REFUSED),
]


def _set_models(conv_dir: Path, **models: str) -> None:
    raw = {**routine_yaml(conv_dir), "models": models}
    (conv_dir / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")


@pytest.fixture
def flagged(tmp_path):
    """A finished two-reply conversation with an uncensored model configured, behind a live app
    whose runner records resumes instead of starting an engine."""
    server = seeded_server(tmp_path)
    for name in ("unc", "other"):
        server.models[name] = ModelConfig(name=name, endpoint="dummy", model=name)
    conv_dir = conv_mod.create_conversation(
        server, slug="c-flag", first_message="Draft the letter."
        + conv_mod.attachment_note(["attachments/old.pdf"]))
    _set_models(conv_dir, main="m", tool_call="m", uncensored="unc")
    run_dir = conv_dir / "runs" / TS
    write_events(run_dir, TWO_REPLIES)
    atomic_write_json(run_dir / "status.json",
                      {"run_id": f"c-flag:{TS}", "state": "finished", "turn": 3})
    with authed_client(server) as c:
        resumed: list[tuple[str, str, str]] = []

        async def fake_resume(cfg, ts, *, reason="resume"):
            resumed.append((cfg.slug, ts, reason))
            return f"{cfg.slug}:{ts}"

        c.app.state.runner.resume = fake_resume
        yield c, server, conv_dir, run_dir, resumed


def _state(conv_dir: Path, run_dir: Path) -> tuple:
    """Everything a flag writes, so a refused one can be shown to have written nothing."""
    return ((run_dir / "transcript.jsonl").read_bytes(),
            (conv_dir / "routine.yaml").read_bytes(),
            sorted(p.name for p in (conv_dir / "inbox").iterdir()),
            sorted(p.name for p in run_dir.iterdir()))


def test_a_reply_says_what_flagging_it_would_do(flagged):
    c, *_ = flagged
    r = c.get(URL, params={"turn": 3, "ts": REPLY2_TS})
    assert r.status_code == 200, r.text
    assert r.json() == {"turn": 3, "ts": REPLY2_TS, "message": ASK, "refused_by": "m",
                        "model": "unc"}


def test_a_flag_redoes_the_reply_on_the_uncensored_model(flagged):
    """The message returns on the composer's own channel, carrying the flag; the other model
    roles keep what they had.
    """
    c, _, conv_dir, run_dir, resumed = flagged
    r = c.post(URL, json={"turn": 3, "ts": REPLY2_TS})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == "unc" and body["kept_through_turn"] == 2
    # the transcript ends where the previous reply ended; the rest is archived beside it
    kept, _ = read_events(run_dir / "transcript.jsonl")
    assert kept == TWO_REPLIES[:5]
    assert REFUSED in (run_dir / body["archive"]).read_text(encoding="utf-8")
    # the uncensored model carries the conversation from here; the other roles are untouched
    assert routine_yaml(conv_dir)["models"] == {"main": "unc", "tool_call": "m", "uncensored": "unc"}
    # the message is re-sent verbatim, on the composer's own channel, carrying the flag
    (msg,) = (conv_dir / "inbox").glob("msg-*.json")
    rec = read_json(msg)
    assert rec["text"] == ASK and rec["via"] == "conversation"
    assert rec["attachments"] == ["attachments/draft.png"]
    assert rec["refusal_flag"] == {"turn": 3, "model": "m", "takeover_model": "unc",
                                   "message": REFUSED, "archive": body["archive"]}
    assert resumed == [("c-flag", TS, "refusal-flag")]


def test_flagging_the_first_reply_resends_the_first_message(flagged):
    """No event carries that message, so it is read back from the conversation's instruction,
    its attachments from the block that lists them.
    """
    c, _, conv_dir, run_dir, _ = flagged
    r = c.post(URL, json={"turn": 2, "ts": REPLY1_TS})
    assert r.status_code == 200, r.text
    kept, _ = read_events(run_dir / "transcript.jsonl")
    assert kept == [HEADER]
    (msg,) = (conv_dir / "inbox").glob("msg-*.json")
    rec = read_json(msg)
    first = (conv_dir / "instruction.md").read_text(encoding="utf-8").rstrip()
    assert rec["text"] == first and rec["text"].startswith("Draft the letter.")
    assert rec["attachments"] == ["attachments/old.pdf"]


def test_with_no_uncensored_model_the_pick_becomes_uncensored_and_main(flagged):
    c, _, conv_dir, _, _ = flagged
    _set_models(conv_dir, main="m", tool_call="m")
    assert c.get(URL, params={"turn": 3, "ts": REPLY2_TS}).json()["model"] is None
    r = c.post(URL, json={"turn": 3, "ts": REPLY2_TS, "model": "other"})
    assert r.status_code == 200, r.text
    assert routine_yaml(conv_dir)["models"] == {
        "main": "other", "tool_call": "m", "uncensored": "other"}


def test_a_switch_left_pending_by_the_reply_cannot_undo_the_takeover(flagged):
    c, _, _, run_dir, _ = flagged
    atomic_write_json(run_dir / "control.json",
                      {"switch_model": {"main": "m", "ts": "late"}, "pause": False})
    assert c.post(URL, json={"turn": 3, "ts": REPLY2_TS}).status_code == 200
    ctrl = read_json(run_dir / "control.json")
    assert ctrl["switch_model"] is None and ctrl["pause"] is False


@pytest.mark.parametrize(("setup", "body", "status", "says"), [
    (None, {"turn": 3, "ts": "not this reply"}, 404, "no reply at turn 3"),
    (None, {"turn": 9, "ts": REPLY2_TS}, 404, "no reply at turn 9"),
    (None, {"turn": 3, "ts": REPLY2_TS, "model": "other"}, 400, "uncensored model is 'unc'"),
    ("no-uncensored", {"turn": 3, "ts": REPLY2_TS}, 400, "pick the model"),
    ("no-uncensored", {"turn": 3, "ts": REPLY2_TS, "model": "ghost"}, 400, "catalog model"),
    ("tiny", {"turn": 3, "ts": REPLY2_TS, "model": "tiny"}, 400, "cannot run a single turn"),
    ("stale-uncensored", {"turn": 3, "ts": REPLY2_TS}, 400, "models.uncensored"),
    ("mid-reply", {"turn": 3, "ts": REPLY2_TS}, 409, "mid-reply"),
    ("busy", {"turn": 3, "ts": REPLY2_TS}, 409, "nothing was changed"),
])
def test_a_refused_flag_leaves_the_conversation_untouched(flagged, setup, body, status, says):
    c, server, conv_dir, run_dir, resumed = flagged
    if setup in ("no-uncensored", "tiny"):
        _set_models(conv_dir, main="m")
        server.models["tiny"] = ModelConfig(name="tiny", endpoint="dummy", model="t",
                                            context_tokens=16_384, max_tokens=16_384)
    elif setup == "stale-uncensored":
        _set_models(conv_dir, main="m", tool_call="m", uncensored="retired")
    elif setup == "mid-reply":
        atomic_write_json(run_dir / "status.json", {"state": "running", "turn": 3})
    elif setup == "busy":
        c.app.state.runner.draining = True
    before = _state(conv_dir, run_dir)
    r = c.post(URL, json=body)
    assert r.status_code == status, r.text
    assert says in r.json()["detail"]
    assert _state(conv_dir, run_dir) == before and resumed == []


def test_a_reply_no_message_opened_is_refused_untouched(flagged):
    c, _, conv_dir, run_dir, resumed = flagged
    events = [*TWO_REPLIES[:6], turn(3), obs(3),
              turn(4, "finish", status="ok", summary=REFUSED), reply(4, REPLY2_TS, REFUSED)]
    write_events(run_dir, events)
    before = _state(conv_dir, run_dir)
    r = c.post(URL, json={"turn": 4, "ts": REPLY2_TS})
    assert r.status_code == 400 and "nothing to re-send" in r.json()["detail"]
    assert _state(conv_dir, run_dir) == before and resumed == []


def test_only_a_conversation_reply_can_be_flagged(flagged, make_routine):
    c, _, _, _, resumed = flagged
    run_dir = make_routine(slug="plainr") / "runs" / TS
    write_events(run_dir, TWO_REPLIES)
    atomic_write_json(run_dir / "status.json", {"state": "finished", "turn": 3})
    r = c.post(f"/api/runs/plainr:{TS}/flag-refusal", json={"turn": 3, "ts": REPLY2_TS})
    assert r.status_code == 400 and "conversation only" in r.json()["detail"]
    assert len(read_events(run_dir / "transcript.jsonl")[0]) == len(TWO_REPLIES)
    assert resumed == []


def test_the_flag_is_recorded_before_the_re_sent_message_and_the_model_never_reads_it(
        make_routine, scripted):
    """The engine is the transcript's only writer, so the flag rides the re-sent message and
    the delivering leg writes it as a `refusal` event of the operator's: a record for a reader.
    """
    d = make_routine(slug="flagr")
    scripted([write_file("state/plan.md", content="plan"), finish(summary="first draft")])
    run_routine(d, scripted_server(d), run_ts=TS)
    inbox.file_message(d, "make it angrier", via="conversation")
    scripted([finish(summary=REFUSED)])
    run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    run_dir = d / "runs" / TS
    events, _ = read_events(run_dir / "transcript.jsonl")
    flagged_reply = [e for e in events if e["type"] == "finish"][-1]

    cut = rewind_transcript(run_dir, before_reply=(flagged_reply["turns"],
                                                   flagged_reply["ts"]))
    assert cut is not None
    flag = {"turn": flagged_reply["turns"], "model": "scripted/test-model",
            "takeover_model": "unc", "message": REFUSED, "archive": cut["archive"]}
    inbox.file_message(d, "make it angrier", via="conversation",
                       extra={"refusal_flag": flag})
    ep = scripted([finish(summary="Here is the angrier letter.")])
    status, _ = run_routine(d, scripted_server(d), run_ts=TS, resume_from=TS)
    assert status == "ok"

    events, _ = read_events(run_dir / "transcript.jsonl")
    at = next(i for i, e in enumerate(events) if e["type"] == "refusal")
    assert events[at]["payload"] == {"where": "operator", **flag}
    assert events[at + 1]["type"] == "user_injection"
    assert events[at + 1]["payload"]["text"] == "make it angrier"
    assert [e["type"] for e in events].count("refusal") == 1
    # the model reads the message, not the record — and nothing of the discarded reply
    prompt = ep.calls[0]["messages"]
    assert any(m["role"] == "user" and m["content"].endswith("make it angrier")
               for m in prompt[1:])
    assert not any(REFUSED in str(m["content"]) for m in prompt)
