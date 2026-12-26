"""A run's transcript file: what the writer appends, and what a tailer reads back from it while it
grows, after retention rotated it, and past a line it cannot read."""

import gzip
import json
import logging

import pytest

from rsched.cli.render import render_event
from rsched.engine.actions import route
from rsched.runs.transcript import Transcript, read_events, stream_events
from scripted_endpoint import finish
from scripted_run import probe, run_scripted


def test_what_is_written_reads_back_and_a_tail_from_the_end_is_empty(tmp_path):
    """The offset a read returns is where the next one starts, so a poll with nothing new is
    empty.
    """
    path = tmp_path / "transcript.jsonl"
    t = Transcript(path)
    t.header(run_id="r:20260708-070000", routine="r", workflow={"slug": "w"},
             orchestrator={"endpoint": "e", "model": "m"})
    t.event("assistant_action", {"kind": "util", "name": "ls", "say": "s"}, turn=1,
            usage={"in": 1, "out": 2})
    t.event("observation", {"kind": "util", "name": "ls", "exit": 0}, turn=1)
    t.close()

    events, offset = read_events(path)
    assert [e["type"] for e in events] == ["header", "assistant_action", "observation"]
    assert events[1]["usage"] == {"in": 1, "out": 2}
    # tail from offset: nothing new yet
    more, offset2 = read_events(path, offset)
    assert more == [] and offset2 == offset


def test_an_observer_sees_every_event_the_file_holds(tmp_path):
    """The command line's live stream rides on it."""
    seen = []
    t = Transcript(tmp_path / "t.jsonl", on_event=seen.append)
    t.header(run_id="r:1", routine="r", workflow={"slug": "w"},
             orchestrator={"endpoint": "e", "model": "m"})
    t.event("finish", {"status": "ok", "summary": "s"})
    t.close()
    assert [o["type"] for o in seen] == ["header", "finish"]
    events, _ = read_events(tmp_path / "t.jsonl")
    assert [e["type"] for e in events] == ["header", "finish"]   # disk saw the same events


def test_reopening_a_transcript_appends_to_it(tmp_path):
    """A resumed leg opens the same file: what the earlier leg wrote is never rewritten."""
    path = tmp_path / "transcript.jsonl"
    for summary in ("first leg", "second leg"):
        leg = Transcript(path)
        leg.event("finish", {"summary": summary})
        leg.close()
    events, _ = read_events(path)
    assert [e["payload"]["summary"] for e in events] == ["first leg", "second leg"]


def test_a_line_still_being_written_is_held_back_until_it_ends(tmp_path):
    """A tailer polls while the engine writes: it never sees half an event, and never loses one."""
    path = tmp_path / "t.jsonl"
    full = json.dumps({"type": "finish", "payload": {}}) + "\n"
    partial = json.dumps({"type": "error", "payload": {}})[:-4]  # no newline, broken JSON
    path.write_text(full + partial, encoding="utf-8")
    events, offset = read_events(path)
    assert len(events) == 1 and offset == len(full.encode())
    # complete the partial line → next read from offset picks it up
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "error", "payload": {}})[-4:] + "\n")
    events2, offset2 = read_events(path, offset)
    assert len(events2) == 1 and events2[0]["type"] == "error" and offset2 > offset


def test_a_line_cut_inside_a_multibyte_character_is_held_back(tmp_path):
    """Only a complete line is decoded: a poll can land in the middle of an em dash, and the
    reader waits for the rest of the line instead of raising.
    """
    path = tmp_path / "t.jsonl"
    full = (json.dumps({"type": "finish", "payload": {}}) + "\n").encode()
    line = json.dumps({"type": "error", "payload": {"message": "a — b"}},
                      ensure_ascii=False).encode() + b"\n"
    cut = line.index("—".encode()) + 1          # one byte into the em dash
    path.write_bytes(full + line[:cut])

    events, offset = read_events(path)
    assert [e["type"] for e in events] == ["finish"] and offset == len(full)
    with path.open("ab") as fh:                      # the writer finishes the line
        fh.write(line[cut:])
    events2, offset2 = read_events(path, offset)
    assert events2[0]["payload"]["message"] == "a — b"
    assert offset2 == len(full) + len(line)


@pytest.mark.parametrize("bad", ["{this is not json}", '["a", "list"]', '"a string"', "42", "null"])
def test_a_line_that_is_not_an_event_object_is_skipped_and_said(tmp_path, caplog, bad):
    """Every reader does `ev.get(...)`, so valid JSON that is no object is as unreadable as broken
    JSON. The events around it survive, and its bytes count, so it is skipped exactly once."""
    path = tmp_path / "t.jsonl"
    body = json.dumps({"type": "header"}) + f"\n{bad}\n" + json.dumps({"type": "finish"}) + "\n"
    path.write_text(body, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="rsched.transcript"):
        events, offset = read_events(path)
    assert [e["type"] for e in events] == ["header", "finish"]
    assert offset == len(body.encode())
    assert caplog.text.count("skipping malformed line") == 1
    assert [e["type"] for e in stream_events(path)] == ["header", "finish"]


def test_a_type_the_reader_does_not_know_costs_it_nothing_else(tmp_path):
    """The vocabulary is held where an event is written. A reader meeting a type from another
    version hands it on in its place, and the events after it are read."""
    path = tmp_path / "t.jsonl"
    types = ["header", "from_a_newer_engine", "finish"]
    path.write_text("".join(json.dumps({"type": t}) + "\n" for t in types), encoding="utf-8")
    assert [e["type"] for e in read_events(path)[0]] == types
    assert [e["type"] for e in stream_events(path)] == types


def test_a_rotated_transcript_is_read_under_either_name(tmp_path):
    """Retention leaves `<path>.gz` in the plain file's place; a caller keeps asking for the
    plain one.
    """
    path = tmp_path / "t.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "header"}) + "\n")
        fh.write(json.dumps({"type": "finish", "payload": {}}) + "\n")
    events, _ = read_events(path)
    assert [e["type"] for e in events] == ["header", "finish"]
    # plain path that only exists gzipped is found too
    events, _ = read_events(tmp_path / "t.jsonl")
    assert len(events) == 2


def test_a_rotated_transcript_keeps_events_quoting_unicode_line_separators(tmp_path):
    """The writer leaves U+2028, U+2029 and U+0085 raw inside a line, and scraped web text
    carries them: a line ends at the newline byte alone, or rotation would cut those events in
    half.
    """
    plain = tmp_path / "transcript.jsonl"
    t = Transcript(plain)
    for text in ("line separator", "paragraph separator", "next\x85line"):
        t.event("observation", {"kind": "util", "stdout": text})
    t.event("finish", {"status": "ok", "summary": "done"})
    t.close()
    live, _ = read_events(plain)
    with plain.open("rb") as src, gzip.open(tmp_path / "transcript.jsonl.gz", "wb") as dst:
        dst.write(src.read())
    plain.unlink()

    rotated, _ = read_events(plain)
    assert rotated == live
    assert [e["payload"].get("stdout") for e in rotated[:3]] == [
        "line separator", "paragraph separator", "next\x85line"]


def test_a_rotated_transcript_honours_the_offset(tmp_path):
    """An offset is a byte position and both files hold the same bytes, so a tailer that meets
    the rotated file gets only what follows its offset, not the whole run again.
    """
    first = (json.dumps({"type": "header"}) + "\n").encode()
    second = (json.dumps({"type": "finish", "payload": {}}) + "\n").encode()
    with gzip.open(tmp_path / "t.jsonl.gz", "wb") as fh:
        fh.write(first + second)

    events, offset = read_events(tmp_path / "t.jsonl", len(first))
    assert [e["type"] for e in events] == ["finish"]
    assert offset == len(first) + len(second)
    assert read_events(tmp_path / "t.jsonl", offset) == ([], offset)   # nothing new, ever


def test_a_call_a_person_stopped_leaves_its_own_event_and_no_other_call_does(
        make_routine, scripted, monkeypatch):
    """In outcomes alone a stopped call reads like one that failed fast. An aborted run's call is
    not one either: `aborted` already says that."""
    ran = route.dispatch_checked
    ends = {"stopped": {"cancelled": True, "exit": 125}, "aborted": {"aborted": True, "exit": 125}}

    def ending(loop, action, ctx):
        return {**ran(loop, action, ctx), **ends.get(action.get("say"), {})}

    monkeypatch.setattr(route, "dispatch_checked", ending)
    *_, events = run_scripted(make_routine, scripted, [
        probe(), probe(say="stopped"), probe(say="aborted"), finish()])
    stopped = [e for e in events if e["type"] == "action_cancelled"]
    assert [(e["turn"], e["payload"]) for e in stopped] == [
        (2, {"kind": "write_file", "brief": "state/probe.txt", "exit": 125})]
    at = events.index(stopped[0])
    assert (events[at - 1]["type"], events[at - 1]["turn"]) == ("observation", 2)


@pytest.mark.parametrize(("payload", "names"), [
    ({"kind": "shell", "brief": "sleep 600", "exit": 125}, ("shell", "sleep 600")),
    ({"kind": "util"}, ("util",)),
])
def test_a_stopped_call_reads_as_the_persons_act_on_the_command_line(payload, names):
    """What matters is that somebody intervened, so a call with no brief says it too."""
    line = render_event({"type": "action_cancelled", "turn": 7, "payload": payload})
    assert "cancelled by the user" in line
    assert all(name in line for name in names)
