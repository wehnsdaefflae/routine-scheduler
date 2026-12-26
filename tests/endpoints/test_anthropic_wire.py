"""The `anthropic` adapter on the wire: the request it builds, where it marks the cache, the reply it
reads into a Completion, and what it stops sending to a model that refuses it. No network.
"""

from __future__ import annotations

from json import dumps, loads

import pytest

import rsched.endpoints.wire.anthropic_api as anth_mod
from http_replies import MESSAGES, BrokenJSONResponse, FakeResponse, answering
from rsched.config import EndpointConfig
from rsched.endpoints.base import EndpointError
from rsched.endpoints.wire.anthropic_api import AnthropicEndpoint

_ANTH_OK = {"content": [{"type": "tool_use", "name": "action", "input": {"say": "s", "kind": "finish"}}],
            "usage": {"input_tokens": 1, "output_tokens": 1}}
# The forced tool_choice (an endpoint configured `forced`, and the re-ask of an unreadable
# reply) and the one every schema'd call sends by default — pinned as the literal wire shapes.
_FORCED = {"type": "tool", "name": "action"}
_ONE_CALL_AT_MOST = {"type": "auto"}   # production `_AUTO`: a reply may chain calls
_FORCED_TOOL_400 = ('{"type":"error","error":{"type":"invalid_request_error","message":'
                    '"tool_choice: type \\"tool\\" and \\"any\\" are not supported for this model."}}')
_UNKNOWN_TOOL_CHOICE_400 = ('{"type":"error","error":{"type":"invalid_request_error",'
                            '"message":"tool_choice: Extra inputs are not permitted"}}')
_UNREADABLE = {"content": [{"type": "thinking", "thinking": "", "signature": "s"}],
               "stop_reason": "tool_use", "usage": {"input_tokens": 5, "output_tokens": 40}}


def _anth(**cfg):
    return AnthropicEndpoint(EndpointConfig(
        name="anthropic", kind="anthropic", api_key="sk-test", context_tokens=800000, **cfg))


def _refuses_forced_tool_use(bodies):
    """A fake Messages API for the newest Claude models: a FORCED tool_choice is a 400."""
    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        if json.get("tool_choice", {}).get("type") in ("tool", "any"):
            return FakeResponse(status_code=400, text=_FORCED_TOOL_400)
        return FakeResponse(payload=_ANTH_OK)
    return fake_post


def test_forced_tool_and_parse(monkeypatch, tmp_path):
    keyfile = tmp_path / "anthropic.env"
    keyfile.write_text('ANTHROPIC_API_KEY="sk-test"\n')
    ep = AnthropicEndpoint(EndpointConfig(
        name="anthropic", kind="anthropic", key_env_file=str(keyfile), context_tokens=100))
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, body=json, headers=headers)
        return FakeResponse(payload={
            "content": [{"type": "tool_use", "name": "action", "input": {"say": "s", "kind": "finish"}}],
            "usage": {"input_tokens": 7, "output_tokens": 3}})

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    c = ep.complete(MESSAGES, model="m", schema={"type": "object"})
    assert seen["headers"]["x-api-key"] == "sk-test"
    # prompt caching: system + tools carry static breakpoints, the last message a moving one
    assert seen["body"]["system"] == [{"type": "text", "text": "be brief",
                                       "cache_control": {"type": "ephemeral"}}]
    assert seen["body"]["tools"][0]["cache_control"] == {"type": "ephemeral"}
    assert seen["body"]["tool_choice"] == _ONE_CALL_AT_MOST   # auto: effort reaches the model
    assert all(m["role"] != "system" for m in seen["body"]["messages"])
    last = seen["body"]["messages"][-1]
    assert last["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert last["content"][0]["text"] == "continue"
    assert c.parsed == {"say": "s", "kind": "finish"} and c.usage == {"in": 7, "out": 3}
    assert c.stop_details == {}                       # a readable reply describes nothing


@pytest.mark.parametrize("where", [{"key_env_file": "/nonexistent/absent.env"},
                                   {"key_var": "NO_SUCH_KEY"}])
def test_missing_key(monkeypatch, where):
    """This wire has no keyless backend, so a key found nowhere is an auth failure before any
    request, whether or not a key file was named."""
    monkeypatch.setattr(anth_mod.httpx, "post",
                        lambda *a, **k: pytest.fail("a request went out without a key"))
    ep = AnthropicEndpoint(EndpointConfig(name="anthropic", kind="anthropic", **where))
    with pytest.raises(EndpointError) as exc:
        ep.complete(MESSAGES, model="m")
    assert exc.value.auth


@pytest.mark.parametrize(("status", "attr", "attempts"), [
    (401, "auth", 1),        # auth errors fail fast
    (429, "retryable", 3),   # rate limit → retried
    (529, "retryable", 3),   # overloaded → retried
    (500, "retryable", 3),   # server error → retried
])
def test_http_error_mapping(monkeypatch, status, attr, attempts):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(1)
        return FakeResponse(status_code=status, text="err body")

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError) as exc:
        _anth().complete(MESSAGES, model="m")
    assert getattr(exc.value, attr) and len(calls) == attempts
    assert f"HTTP {status}" in str(exc.value) and "err body" in str(exc.value)


def test_malformed_json_on_200_is_retryable(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(1)
        return BrokenJSONResponse(text="upstream hiccup")

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError) as exc:
        _anth().complete(MESSAGES, model="m")
    assert exc.value.retryable and len(calls) == 3        # went through the retry wrapper
    assert "unparseable JSON" in str(exc.value) and "upstream hiccup" in str(exc.value)


def test_effort_wiring(monkeypatch):
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["body"] = json
        return FakeResponse(payload=_ANTH_OK)

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    _anth().complete(MESSAGES, model="m", effort="xhigh")
    assert seen["body"]["output_config"] == {"effort": "xhigh"}
    _anth().complete(MESSAGES, model="m")                 # no effort → no output_config
    assert "output_config" not in seen["body"]


def test_one_shot_claims_placement_on_its_smallest_block(monkeypatch):
    """A one-shot call (`cacheable=False`) sends a prefix that is never sent again, so a cache
    WRITE costs a surcharge for a read that never comes: it claims its placement on the smallest
    prefix there is."""
    ep = _anth()
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(body=json)
        return FakeResponse(payload={
            "content": [{"type": "tool_use", "name": "action", "input": {"say": "s"}}],
            "usage": {"input_tokens": 7, "output_tokens": 3}})

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)

    def markers() -> int:
        return dumps(seen["body"]).count('"cache_control"')

    # with a schema: the tool definition carries it — the smallest prefix there is
    ep.complete(MESSAGES, model="m", schema={"type": "object"}, cacheable=False)
    assert markers() == 1
    assert seen["body"]["tools"][0]["cache_control"] == {"type": "ephemeral"}
    assert seen["body"]["system"] == "be brief"                  # plain string, not blocks
    assert isinstance(seen["body"]["messages"][-1]["content"], str)
    # a caching decision, not a different request shape
    assert seen["body"]["tool_choice"] == _ONE_CALL_AT_MOST

    # no schema: the system prompt carries it
    ep.complete(MESSAGES, model="m", cacheable=False)
    assert markers() == 1
    assert seen["body"]["system"] == [{"type": "text", "text": "be brief",
                                       "cache_control": {"type": "ephemeral"}}]

    # neither: the first message's first block — the whole prompt, which the proxy would
    # have cached anyway; there is no smaller prefix to claim
    ep.complete([m for m in MESSAGES if m["role"] != "system"], model="m", cacheable=False)
    assert markers() == 1
    assert seen["body"]["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}

    # a CONVERSATION turn is untouched: tools, system and the moving tail breakpoint
    ep.complete(MESSAGES, model="m", schema={"type": "object"})
    assert markers() == 3


def test_cache_usage_captured(monkeypatch):
    """input_tokens excludes cache traffic on this API — the adapter surfaces it as
    cached_in/cache_write, never folded into "in" (the cross-adapter invariant)."""
    monkeypatch.setattr(anth_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "content": [{"type": "text", "text": "hi"}],
        "usage": {"input_tokens": 12, "output_tokens": 3,
                  "cache_read_input_tokens": 9000, "cache_creation_input_tokens": 400}}))
    c = _anth().complete(MESSAGES, model="m")
    assert c.usage == {"in": 12, "out": 3, "cached_in": 9000, "cache_write": 400}


def test_refusal_envelope(monkeypatch):
    """A classifier refusal is an HTTP 200 with stop_reason "refusal", empty content and a
    stop_details mapping: both ride the Completion, so the engine can fail over and name the
    category."""
    monkeypatch.setattr(anth_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "content": [], "stop_reason": "refusal",
        "stop_details": {"type": "refusal", "category": "cyber",
                         "explanation": "declined by the safety classifier"},
        "usage": {"input_tokens": 12, "output_tokens": 0}}))
    c = _anth().complete(MESSAGES, model="m", schema={"type": "object"})
    assert c.text == "" and c.parsed is None
    assert c.stop_reason == "refusal"
    assert c.stop_details == {"type": "refusal", "category": "cyber",
                              "explanation": "declined by the safety classifier"}
    # stop_details is null on every other stop_reason — surfaced as {}
    monkeypatch.setattr(anth_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn",
        "stop_details": None, "usage": {"input_tokens": 1, "output_tokens": 1}}))
    c2 = _anth().complete(MESSAGES, model="m")
    assert c2.stop_reason == "end_turn" and c2.stop_details == {}


def test_cache_control_degradation_on_400(monkeypatch):
    """A gateway that rejects cache_control gets one degraded retry without the markers
    (string-form system restored) — caching is an optimization, never a hard dependency."""
    bodies = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        if "cache_control" in dumps(json):
            return FakeResponse(status_code=400,
                                text='{"error": {"message": "cache_control: unknown field"}}')
        return FakeResponse(payload=_ANTH_OK)

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    c = _anth().complete(MESSAGES, model="m", schema={"type": "object"})
    assert len(bodies) == 2
    degraded = dumps(bodies[1])
    assert "cache_control" not in degraded
    assert bodies[1]["system"] == "be brief"          # block-form collapsed back to a string
    assert c.parsed == {"say": "s", "kind": "finish"}


def test_effort_degradation_on_400(monkeypatch):
    bodies = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        if "output_config" in json:
            return FakeResponse(status_code=400,
                                text='{"error": {"message": "output_config.effort: not supported"}}')
        return FakeResponse(payload=_ANTH_OK)

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    c = _anth().complete(MESSAGES, model="m", effort="high")
    assert len(bodies) == 2 and "output_config" not in bodies[1]
    assert c.parsed == {"say": "s", "kind": "finish"}
    # a 400 unrelated to effort is NOT degraded — it surfaces as-is
    bodies.clear()
    monkeypatch.setattr(anth_mod.httpx, "post",
                        lambda *a, **k: FakeResponse(status_code=400, text="max_tokens too large"))
    with pytest.raises(EndpointError) as exc:
        _anth().complete(MESSAGES, model="m", effort="high")
    assert not exc.value.retryable and "max_tokens too large" in str(exc.value)


def test_temperature_400_degrades_instead_of_failing_the_turn(monkeypatch):
    """`kind: anthropic` is a WIRE: some models on it removed the sampling parameters and answer
    400, others honour them. So the field is sent, and the model that rejects it says so once,
    instead of one filled Settings box failing every turn over."""
    ep = _anth()
    bodies = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        if "temperature" in json:
            return FakeResponse(status_code=400, text=(
                '{"error":{"message":"temperature: Extra inputs are not permitted"}}'))
        return FakeResponse(payload={"content": [{"type": "text", "text": "ok"}],
                                     "usage": {"input_tokens": 7, "output_tokens": 3}})

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    c = ep.complete(MESSAGES, model="claude-opus-5", temperature=0.2, effort="high")
    assert bodies[0]["temperature"] == 0.2            # sent, because the wire is not the model
    assert "temperature" not in bodies[1]             # dropped on the model's own 400
    assert bodies[1]["output_config"] == {"effort": "high"}   # and only temperature dropped
    assert c.text == "ok" and len(bodies) == 2


def test_forced_tool_choice_400_degrades_to_auto(monkeypatch):
    """An endpoint configured `tool_choice: forced` sends the forced choice, and a model that
    refuses forcing answers a non-retryable 400: it gets the call again on `auto`, with the one
    tool still offered."""
    bodies: list = []
    monkeypatch.setattr(anth_mod.httpx, "post", _refuses_forced_tool_use(bodies))
    c = _anth(tool_choice="forced").complete(MESSAGES, model="claude-opus-5-5",
                                             schema={"type": "object"})
    assert [b["tool_choice"] for b in bodies] == [_FORCED, _ONE_CALL_AT_MOST]
    assert bodies[1]["tools"] == bodies[0]["tools"]
    assert c.parsed == {"say": "s", "kind": "finish"}


def test_a_tool_reply_no_action_can_be_read_from_names_its_blocks(monkeypatch):
    """"Empty completion" alone leaves the cause to be guessed, so a reply no action can be read
    from lists what it carried: each block's type, a tool call's name and its input's TYPE,
    never a value (a thought or an input can hold anything)."""
    replies = iter([
        {"content": [{"type": "thinking", "thinking": "a private thought", "signature": "s"},
                     {"type": "tool_use", "name": "mcp__a_b__c_action",
                      "input": {"say": "s", "kind": "finish"}}],
         "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1}},
        {"content": [{"type": "tool_use", "name": "action", "input": '{"kind": "finish"}'}],
         "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1}},
        {"content": [], "stop_reason": "tool_use",
         "usage": {"input_tokens": 1, "output_tokens": 0}},
    ])
    monkeypatch.setattr(anth_mod.httpx, "post", lambda *a, **k: FakeResponse(payload=next(replies)))
    # forced: no re-ask, so each reply is described as it came (the re-ask has its own test)
    renamed, stringly, bare = (_anth(tool_choice="forced").complete(
        MESSAGES, model="m", schema={"type": "object"}) for _ in range(3))
    assert renamed.parsed is None and renamed.text == ""
    assert renamed.stop_details == {
        "unread": "thinking, tool_use 'mcp__a_b__c_action' (input: dict)"}
    assert "private thought" not in str(renamed.stop_details)
    assert stringly.parsed is None
    assert stringly.stop_details == {"unread": "tool_use 'action' (input: str)"}
    assert bare.stop_details == {"unread": "no content blocks"}


def test_degrades_every_field_a_model_rejects_one_400_at_a_time(monkeypatch):
    """A 400 names ONE field and a model can reject several, so the adapter keeps degrading while
    the 400 names something it still sends, and a retry after a transient failure resends what
    is left rather than re-earning every 400."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    bodies: list = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        if "temperature" in json:
            return FakeResponse(status_code=400, text=(
                '{"error":{"message":"temperature: Extra inputs are not permitted"}}'))
        if "output_config" in json:
            return FakeResponse(status_code=400, text=(
                '{"error":{"message":"output_config.effort: not supported for this model"}}'))
        if len(bodies) == 3:
            return FakeResponse(status_code=529, text="overloaded")
        return FakeResponse(payload=_ANTH_OK)

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    c = _anth().complete(MESSAGES, model="claude-sonnet-5-5", schema={"type": "object"},
                         temperature=0.2, effort="high")
    assert c.parsed == {"say": "s", "kind": "finish"}
    assert ["temperature" in b for b in bodies] == [True, False, False, False]
    assert ["output_config" in b for b in bodies] == [True, True, False, False]
    assert all(b["tool_choice"] == _ONE_CALL_AT_MOST for b in bodies)   # never named: kept
    assert len(bodies) == 4               # two 400s, the 529, then the accepted request


def test_a_400_naming_nothing_sent_is_not_retried(monkeypatch):
    """The loop ends where the 400 names nothing still in the body. A gateway that refuses
    even the unforced choice (it does not know the field) loses it entirely — the tool is
    still offered; a 400 after that surfaces as-is instead of looping."""
    bodies = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        return FakeResponse(status_code=400, text=_UNKNOWN_TOOL_CHOICE_400)

    monkeypatch.setattr(anth_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError) as exc:
        _anth().complete(MESSAGES, model="m", schema={"type": "object"})
    assert not exc.value.retryable and "tool_choice" in str(exc.value)
    assert [b.get("tool_choice") for b in bodies] == [_ONE_CALL_AT_MOST, None]
    assert all(b["tools"][0]["name"] == "action" for b in bodies)


def test_offers_the_tool_on_auto_so_the_effort_reaches_the_model(monkeypatch):
    """The Messages API allows thinking only on `auto`, and a proxy strips the effort from a forced
    call, so forcing the tool would make every configured effort meaningless."""
    bodies: list = []
    monkeypatch.setattr(anth_mod.httpx, "post", answering(bodies, _ANTH_OK))
    c = _anth().complete(MESSAGES, model="claude-opus-5", schema={"type": "object"},
                         effort="max")
    assert bodies[0]["tool_choice"] == _ONE_CALL_AT_MOST
    assert bodies[0]["output_config"] == {"effort": "max"}
    assert c.parsed == {"say": "s", "kind": "finish"} and len(bodies) == 1


def test_an_unreadable_auto_reply_is_reasked_forced_once(monkeypatch):
    """`tool_use` with nothing to read cannot cost a run: the same call asks once more with the
    tool forced, and the answer says it was re-asked and what the unread reply carried; its
    usage is both requests'."""
    bodies: list = []
    monkeypatch.setattr(anth_mod.httpx, "post", answering(bodies, _UNREADABLE, _ANTH_OK))
    c = _anth().complete(MESSAGES, model="claude-opus-5", schema={"type": "object"},
                         effort="high")
    assert [b["tool_choice"] for b in bodies] == [_ONE_CALL_AT_MOST, _FORCED]
    assert c.parsed == {"say": "s", "kind": "finish"}
    assert c.stop_details == {"forced_reask": "thinking"}
    assert c.usage == {"in": 6, "out": 41}


def test_a_reask_that_reads_nothing_either_returns_the_first_reply(monkeypatch):
    """When the forced re-ask is unreadable too (or fails), the first reply comes back as it
    was, and the engine's empty-completion handling takes over exactly as without a re-ask —
    one extra request, never a loop. A forced endpoint is never re-asked: it was forced."""
    bodies: list = []
    monkeypatch.setattr(anth_mod.httpx, "post", answering(bodies, _UNREADABLE, _UNREADABLE))
    c = _anth().complete(MESSAGES, model="claude-opus-5", schema={"type": "object"})
    assert c.parsed is None and c.stop_details == {"unread": "thinking"} and len(bodies) == 2
    bodies.clear()
    monkeypatch.setattr(anth_mod.httpx, "post", answering(bodies, _UNREADABLE))
    c = _anth(tool_choice="forced").complete(MESSAGES, model="gpt-6-astra",
                                             schema={"type": "object"})
    assert c.parsed is None and [b["tool_choice"] for b in bodies] == [_FORCED]


def test_a_reply_carries_its_text_beside_its_call_and_every_call(monkeypatch):
    """A thinking model writes its FIRST action as JSON text and the next as the call. Both must
    reach the engine, or the call narrating the first as done runs alone; two calls stay in
    order, `parsed` then `parsed_rest` (F754)."""
    first = {"say": "Adding the fields.", "kind": "edit_file", "path": "m.py",
             "anchor": "a", "replacement": "b"}
    second = {"say": "Fields added. Now reading the runner.", "kind": "read_file",
              "path": "runner.py"}
    dual = {"content": [{"type": "thinking", "thinking": "", "signature": "s"},
                        {"type": "text", "text": dumps(first)},
                        {"type": "tool_use", "name": "action", "input": second}],
            "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 9}}
    two_calls = {"content": [{"type": "tool_use", "name": "action", "input": first},
                             {"type": "tool_use", "name": "action", "input": second}],
                 "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 9}}
    bodies: list = []
    monkeypatch.setattr(anth_mod.httpx, "post", answering(bodies, dual, two_calls))
    c = _anth().complete(MESSAGES, model="claude-opus-5", schema={"type": "object"})
    assert loads(c.text) == first and c.parsed == second
    c = _anth().complete(MESSAGES, model="claude-opus-5", schema={"type": "object"})
    assert c.parsed == first and c.parsed_rest == [second]
