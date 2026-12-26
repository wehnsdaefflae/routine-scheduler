"""A conversation in the Messages API's own shape: past actions go as CALLS of the action tool and their
observations as the results, so a thinking model ends its reply at the call; and a cache claim marks
only what it has to.
"""

from __future__ import annotations

import json

import rsched.endpoints.wire.anthropic_api as anth_mod
from http_replies import MESSAGES, answering
from rsched.config import EndpointConfig
from rsched.endpoints.wire.anthropic_api import AnthropicEndpoint
from rsched.endpoints.wire.anthropic_messages import (
    CLAIM_SLICE_CHARS,
    _claimed_text,
    claim_placement,
    merge_consecutive,
    native_turns,
    split_system,
    strip_cache_control,
)

READ = {"say": "Reading the stage.", "kind": "read_file", "path": "stages/a.md"}
EDIT = {"say": "Adding the field.", "kind": "edit_file", "path": "m.py", "anchor": "a",
        "replacement": "b"}
HISTORY = [
    {"role": "user", "content": "Begin run x."},
    {"role": "assistant", "content": json.dumps(READ)},
    {"role": "user", "content": "OBSERVATION (read_file stages/a.md): body"},
    {"role": "assistant", "content": json.dumps(EDIT)},
    {"role": "user", "content": "OBSERVATION (edit_file m.py): 1 replacement"},
]


def test_split_system():
    system, rest = split_system(MESSAGES)
    assert system == "be brief"
    assert [m["role"] for m in rest] == ["user", "assistant", "user"]


def test_merge_consecutive_same_role():
    merged = merge_consecutive([
        {"role": "user", "content": "a"}, {"role": "user", "content": "b"},
        {"role": "assistant", "content": "c"}, {"role": "user", "content": "d"},
    ])
    assert [m["role"] for m in merged] == ["user", "assistant", "user"]
    assert merged[0]["content"] == "a\n\nb"


def test_each_action_is_a_call_and_the_next_message_its_result():
    out = native_turns(HISTORY, "action")
    assert out[0] == HISTORY[0]
    assert out[1] == {"role": "assistant", "content": [
        {"type": "tool_use", "id": "rs_00001", "name": "action", "input": READ}]}
    assert out[2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "rs_00001", "content": HISTORY[2]["content"]}]}
    assert out[3]["content"][0]["input"] == EDIT
    assert out[4]["content"][0]["tool_use_id"] == out[3]["content"][0]["id"] == "rs_00003"


def test_a_message_renders_the_same_bytes_on_every_later_turn():
    """The caching contract: the rendering is positional, so growing the list never changes
    a message already sent — the cached prefix holds."""
    later = [*HISTORY, {"role": "assistant", "content": json.dumps(READ)},
             {"role": "user", "content": "OBSERVATION (read_file stages/a.md): body"}]
    short, long_ = native_turns(HISTORY, "action"), native_turns(later, "action")
    assert json.dumps(long_[:len(short)]) == json.dumps(short)


def test_what_is_not_one_json_object_stays_text_and_so_does_its_answer():
    debris = [{"role": "user", "content": "Begin."},
              {"role": "assistant", "content": '{"say": "cut off at 4000 chars", "kind": "wri'},
              {"role": "user", "content": "Your previous reply was not a valid action"}]
    assert native_turns(debris, "action") == debris


def test_media_rides_after_the_result_and_a_call_with_no_answer_stays_text():
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": "AA=="}}
    viewed = [{"role": "assistant", "content": json.dumps(READ)},
              {"role": "user", "content": [{"type": "text", "text": "OBSERVATION"}, image]}]
    out = native_turns(viewed, "action")
    assert out[1]["content"] == [{"type": "tool_result", "tool_use_id": "rs_00000",
                                  "content": [{"type": "text", "text": "OBSERVATION"}]}, image]
    dangling = HISTORY[:2]
    assert native_turns(dangling, "action") == dangling


def _sent(monkeypatch, endpoint, **kw) -> list:
    bodies: list = []
    monkeypatch.setattr(anth_mod.httpx, "post", answering(bodies, {
        "content": [{"type": "tool_use", "name": "action", "input": READ}],
        "usage": {"input_tokens": 1, "output_tokens": 1}}))
    endpoint.complete(HISTORY, model="claude-opus-5", **kw)
    return bodies[0]["messages"]


def test_the_adapter_sends_calls_on_auto_and_text_where_no_tool_or_a_forced_one(monkeypatch):
    """On `auto` with the tool offered — the path a thinking model double-emits on. A call
    with no schema offers no tool (the API refuses a tool_use without one), and a forced route
    keeps the text history it was validated on."""
    auto = AnthropicEndpoint(EndpointConfig(name="a", kind="anthropic", api_key="k"))
    sent = _sent(monkeypatch, auto, schema={"type": "object"})
    assert sent[1]["content"][0]["type"] == "tool_use"
    assert sent[2]["content"][0]["type"] == "tool_result"
    assert sent[-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}   # tail marker
    plain = _sent(monkeypatch, auto)
    assert plain[1]["content"] == json.dumps(READ)
    forced = AnthropicEndpoint(EndpointConfig(name="f", kind="anthropic", api_key="k",
                                              tool_choice="forced"))
    assert _sent(monkeypatch, forced, schema={"type": "object"})[1]["content"] == json.dumps(READ)


def test_a_one_shot_claim_covers_only_a_short_slice_of_a_long_text():
    """With no tool to mark, the claim rides a SLICE of the first text — never the whole of a
    long system prompt or single-message prompt, which would write exactly what the claim keeps
    out. The cut falls at a line break, else a space, else the slice's end, and the blocks join
    back into the original text byte for byte."""
    def joined(blocks):
        return "".join(b["text"] for b in blocks)

    def marked(blocks):
        return [b for b in blocks if "cache_control" in b]

    lines = "".join(f"line {i}: " + "w " * 30 + "\n" for i in range(200))   # ~13k chars
    for text in (lines,                                      # cut after a line break
                 "word " * 3_000,                            # no line break: after a space
                 "x" * 5_000):                               # no whitespace: at the slice end
        blocks = _claimed_text(text)
        assert joined(blocks) == text
        assert len(blocks) == 2 and marked(blocks) == blocks[:1]
        assert 0 < len(blocks[0]["text"]) <= CLAIM_SLICE_CHARS
    assert _claimed_text(lines)[0]["text"].endswith("\n")
    # short already: one marked block; a cut that would leave a blank half: one marked block
    assert _claimed_text("brief") == [{"type": "text", "text": "brief",
                                       "cache_control": {"type": "ephemeral"}}]
    assert len(_claimed_text("y" * CLAIM_SLICE_CHARS + "   ")) == 1

    # a single-message prompt and a long system prompt are both sliced, never marked whole
    one = claim_placement({"messages": [{"role": "user", "content": lines}]})
    blocks = one["messages"][0]["content"]
    assert joined(blocks) == lines and len(marked(blocks)) == 1
    sys = claim_placement({"system": lines, "messages": [{"role": "user", "content": "go"}]})
    assert joined(sys["system"]) == lines and len(marked(sys["system"])) == 1
    assert sys["messages"][0]["content"] == "go"
    # …and a degraded retry rejoins the system prompt exactly, adding nothing at the cut
    assert strip_cache_control(sys)["system"] == lines

    # a media message: its leading text is sliced and the files follow untouched; one that
    # OPENS with a file has no text to slice, so the file carries the claim
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "x"}}
    media = claim_placement({"messages": [{"role": "user", "content": [
        {"type": "text", "text": lines}, image]}]})["messages"][0]["content"]
    assert joined(media[:2]) == lines and media[2] == image and len(marked(media)) == 1
    bare = claim_placement({"messages": [{"role": "user", "content": [image]}]})
    assert bare["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
