"""ENGINE NOTES — one seam writes them, one renderer replays them."""

from types import SimpleNamespace

from rsched.engine.loop import enginenote
from rsched.engine.loop.history import replay_messages


def _loop():
    events = []
    return SimpleNamespace(
        messages=[],
        ctx=SimpleNamespace(transcript=SimpleNamespace(
            event=lambda kind, payload: events.append({"type": kind, "payload": payload}))),
    ), events


def test_a_note_is_recorded_verbatim_and_replays_as_an_engine_note():
    loop, events = _loop()
    enginenote.append(loop, "the middle of this conversation is about to be ARCHIVED —\n"
                            "you have this turn to externalize what matters.")

    # what the model read and what the transcript kept are ONE string
    assert events[0]["payload"]["source"] == "engine"
    assert events[0]["payload"]["text"] in loop.messages[0]["content"]
    assert loop.messages[0]["content"].startswith("ENGINE NOTE: ")

    replayed, _turn, _records = replay_messages(events)
    assert replayed == loop.messages          # byte-identical on resume


def test_a_resumed_leg_with_nothing_above_it_is_framed_as_a_kickoff():
    """A rewind can cut a run back to before its first reply. Told to continue from the last
    observation and not to restart, the leg would have no permitted action at all, so an empty
    window is framed as a kickoff."""
    from rsched.runs.rewind import resume_framing

    carried = resume_framing([{"role": "user", "content": "task"},
                              {"role": "assistant", "content": "did a thing"}])
    empty = resume_framing([{"role": "user", "content": "task"}])

    assert carried != empty
    # the ordinary leg keeps its own history and must not restart
    assert "continue from the last observation" in carried
    assert "do NOT restart from step 1" in carried
    # the emptied one is a kickoff: it NEGATES both halves of the sentence above rather than
    # merely dropping them (the words "continue from" do appear — inside "no conversation to
    # continue from", which is the point), and sends the run to step 1 instead of forbidding it
    assert "continue from the last observation" not in empty
    assert "no conversation to continue from" in empty
    assert "step 1" in empty and "do NOT restart" not in empty
    # …and it says WHY the window is empty, so the run does not read it as a malfunction
    assert "discarded" in empty
    # the predicate is the ASSISTANT turn, not the message count: a cut leaves the header and
    # the engine may already have appended notes of its own above the user's message
    assert resume_framing([{"role": "user", "content": "a"},
                           {"role": "user", "content": "b"}]) == empty


def test_a_leg_whose_last_turn_accepted_nothing_is_told_what_it_sent_and_why():
    """Rejected replies never enter the prompt, so a leg resumed after a turn that spent every
    attempt would be told it was interrupted and shown nothing of what stopped it. The framing
    quotes each reply with its refusal. A run whose FIRST turn was the one refused has nothing
    above and nothing discarded, so it is sent to step 1 without being told of a cut."""
    from rsched.runs.rewind import resume_framing

    above = [{"role": "user", "content": "task"}, {"role": "assistant", "content": "did"}]
    refused = [{"raw": '{"kind": "ask_user",\n "request": "permission:x"}',
                "message": "request: 'permission:x' is not a grant-entity id"},
               {"raw": '{"kind": "ask_user", "request": "machine:t9"}',
                "message": "no machine 't9' in the instance catalog"}]
    plain, told = resume_framing(above), resume_framing(above, refused)

    assert told.startswith(plain)             # the interruption framing stands, then the facts
    assert "no reply of its last turn was accepted" in told and "each of the 2 below" in told
    assert '1. SENT: {"kind": "ask_user", "request": "permission:x"}' in told   # one line each
    assert "   REFUSED: request: 'permission:x' is not a grant-entity id" in told
    assert told.index("permission:x") < told.index("machine:t9")               # oldest first
    assert "was accepted" not in plain
    unlanded = resume_framing([{"role": "user", "content": "task"}], refused)
    assert "never had a reply accepted" in unlanded and "step 1" in unlanded
    assert "discarded" not in unlanded and "continue from the last observation" not in unlanded
    assert "   REFUSED: no machine 't9' in the instance catalog" in unlanded


def _rejected(raw: str, message: str) -> dict:
    return {"type": "error", "payload": {"where": "schema", "raw": raw, "message": message}}


def test_the_refused_replies_are_the_errors_standing_before_an_unauthored_finish():
    """Only a turn that spent every attempt leaves its rejections directly before the finish: a
    turn that recovered is followed by its action, and an authored finish was itself accepted."""
    from rsched.engine.loop.history import unaccepted_replies

    recovered = [_rejected("a", "first"),
                 {"type": "assistant_action", "turn": 1, "payload": {"kind": "read_file"}},
                 {"type": "observation", "turn": 1, "payload": {"kind": "read_file"}}]
    spent = [*recovered, _rejected("b", "second"),
             {"type": "user_injection", "payload": {"text": "a note", "source": "engine"}},
             {"type": "error", "payload": {"where": "schema", "message": "format disabled"}},
             _rejected("c", "third"),
             {"type": "finish", "payload": {"status": "failed", "authored": False}}]

    assert unaccepted_replies(spent) == [{"raw": "b", "message": "second"},
                                         {"raw": "c", "message": "third"}]
    # the next leg's own events follow the finish and change nothing about the leg before
    assert len(unaccepted_replies([*spent, {"type": "user_injection",
                                            "payload": {"text": "retry"}}])) == 2
    assert unaccepted_replies(recovered) == []                       # never finished
    assert unaccepted_replies([*recovered, {"type": "finish",
                                            "payload": {"authored": True}}]) == []
    authored = [*spent[:-1], {"type": "finish", "payload": {"authored": True}}]
    assert unaccepted_replies(authored) == []


def test_a_note_the_resume_re_authors_is_not_replayed():
    """`replay=False` marks the notes `boot` writes afresh on every leg — the resume framing
    and the setup-gap list. Replaying them too would stack one copy per leg."""
    loop, events = _loop()
    enginenote.append(loop, "this run was interrupted and is now RESUMED.", replay=False)
    enginenote.append(loop, "the user bound the general rule 'x' to this routine")

    assert len(loop.messages) == 2            # the live leg reads both
    replayed, _turn, _records = replay_messages(events)
    assert len(replayed) == 1
    assert "general rule" in replayed[0]["content"]


def test_a_real_user_message_still_replays_as_a_user_message():
    events = [
        {"type": "user_injection", "payload": {"text": "did you send the ping?"}},
        {"type": "user_injection", "payload": {"text": "REPORT R7 from routine x: look at y",
                                               "report": True}},
    ]
    replayed, _turn, _records = replay_messages(events)
    assert replayed[0]["content"] == "USER MESSAGE (injected mid-run):\ndid you send the ping?"
    # a delivered report carries its own sender heading — calling it a USER MESSAGE would
    # name the wrong sender
    assert replayed[1]["content"].startswith("REPORT (injected mid-run):\n")


def test_a_slash_command_replays_as_the_one_message_it_was_live():
    """Live, a user command is ONE message: the command plus its result. It is RECORDED as an
    injection plus an observation, and replayed as two messages the prefix could not match the
    leg that wrote it."""
    from rsched.engine.loop.feeds import command_message

    obs = {"kind": "user_command", "error": "no such util"}
    events = [
        {"type": "user_injection", "payload": {"text": "/util name=ghost", "command": True}},
        {"type": "observation", "payload": {**obs, "user_command": True}},
    ]
    replayed, _turn, _records = replay_messages(events)
    assert len(replayed) == 1
    assert replayed[0]["content"] == command_message("/util name=ghost",
                                                     {**obs, "user_command": True})
