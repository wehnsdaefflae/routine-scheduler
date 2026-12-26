"""The `openai` adapter on the wire: the request it builds, the reply it reads into a Completion, and the
one retry it makes without a field the backend refuses. No network.
"""

from __future__ import annotations

import pytest

import rsched.endpoints.wire.openai_compat as oai_mod
from http_replies import MESSAGES, BrokenJSONResponse, FakeResponse, answering
from rsched.config import EndpointConfig
from rsched.endpoints.base import EndpointError
from rsched.endpoints.usage import cache_read_share
from rsched.endpoints.wire.openai_compat import OpenAICompatEndpoint


def _oai(schema_mode="json_schema"):
    return OpenAICompatEndpoint(EndpointConfig(
        name="vllm-local", kind="openai", base_url="http://x/v1",
        api_key="k", schema_mode=schema_mode, context_tokens=9000, temperature=0.2))


def test_request_and_usage(monkeypatch):
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, body=json, headers=headers)
        return FakeResponse(payload={
            "choices": [{"message": {"content": '{"say":"s","kind":"finish","status":"ok","summary":"d"}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}})

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    c = _oai().complete(MESSAGES, model="m", schema={"type": "object"})
    assert seen["url"] == "http://x/v1/chat/completions"
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert seen["body"]["response_format"]["json_schema"]["strict"] is True
    assert seen["body"]["temperature"] == 0.2
    assert seen["headers"]["Authorization"] == "Bearer k"
    assert c.usage == {"in": 10, "out": 5} and "finish" in c.text


def test_cached_tokens_kept_out_of_in(monkeypatch):
    """cached_tokens arrives as a subset of prompt_tokens on this wire, so the adapter subtracts
    it: "in" is fresh input only on every adapter, which is what a token budget counts."""
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {"content": "x"}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 5,
                  "prompt_tokens_details": {"cached_tokens": 896}}}))
    c = _oai().complete(MESSAGES, model="m")
    assert c.usage == {"in": 104, "out": 5, "cached_in": 896}
    assert c.usage["in"] + c.usage["cached_in"] == 1000   # fresh + cached = the full prompt


def test_openrouter_cache_writes_are_folded_into_usage(monkeypatch):
    """`cache_read_share` is reads over reads plus writes: with the writes dropped it answers None
    for the whole endpoint, and a prefix re-written every turn looks like any other."""
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {"content": "x"}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 5,
                  "prompt_tokens_details": {"cached_tokens": 700,
                                            "cache_write_tokens": 200}}}))
    c = _oai().complete(MESSAGES, model="anthropic/claude-opus-5")
    # on THIS wire prompt_tokens is the total, so writes come OUT of "in" as reads do
    assert c.usage == {"in": 100, "out": 5, "cached_in": 700, "cache_write": 200}
    assert c.usage["in"] + c.usage["cached_in"] + c.usage["cache_write"] == 1000
    assert cache_read_share(c.usage) == 700 / 900


def test_openrouter_marks_anthropic_models_for_caching(monkeypatch):
    """Anthropic models cache ONLY where a breakpoint says to, and routing one through an
    aggregator adds no implicit caching: without the marker every turn re-sends its whole prefix
    at full price. Every other model on this wire caches implicitly and gets nothing."""
    seen = []

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.append(json)
        return FakeResponse(payload={
            "choices": [{"message": {"content": "x"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}})

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    ep = OpenAICompatEndpoint(EndpointConfig(
        name="OpenRouter", kind="openai", base_url="https://openrouter.ai/api/v1",
        api_key="k", schema_mode="json_schema"))
    ep.complete(MESSAGES, model="anthropic/claude-opus-5")
    assert seen[-1]["cache_control"] == {"type": "ephemeral"}
    ep.complete(MESSAGES, model="z-ai/glm-5.3")          # caches implicitly — no marker
    assert "cache_control" not in seen[-1]
    # a ONE-SHOT call's prefix is never sent again: the write would buy a read that never comes
    ep.complete(MESSAGES, model="anthropic/claude-opus-5", cacheable=False)
    assert "cache_control" not in seen[-1]


def test_extra_body_merged_and_provider_captured(monkeypatch):
    """extra_body (aggregator routing) lands in every request body; the serving provider
    reported by the aggregator is captured on the Completion."""
    ep = OpenAICompatEndpoint(EndpointConfig(
        name="orx", kind="openai", base_url="http://x/v1", api_key="k",
        extra_body={"provider": {"ignore": ["StreamLake"]}}))
    bodies: list = []
    monkeypatch.setattr(oai_mod.httpx, "post", answering(bodies, {
        "choices": [{"message": {"content": '{"ok": true}'}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2}, "provider": "Fireworks"}))
    c = ep.complete([{"role": "user", "content": "hi"}], model="m")
    assert bodies[0]["provider"] == {"ignore": ["StreamLake"]}
    assert c.provider == "Fireworks"


def test_schema_mode_degradation(monkeypatch):
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["body"] = json
        return FakeResponse(payload={"choices": [{"message": {"content": "x"}}]})

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    _oai("none").complete(MESSAGES, model="m", schema={"type": "object"})
    assert "response_format" not in seen["body"]


def test_key_from_env_file(monkeypatch, tmp_path):
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    keyfile = tmp_path / "openrouter.env"
    keyfile.write_text("# key\nOPENROUTER_API_KEY='sk-or-test'\n")
    ep = OpenAICompatEndpoint(EndpointConfig(
        name="openrouter", kind="openai", base_url="http://x/v1",
        key_env_file=str(keyfile), key_var="OPENROUTER_API_KEY"))
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["headers"] = headers
        return FakeResponse(payload={"choices": [{"message": {"content": "x"}}]})

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    ep.complete(MESSAGES, model="m")
    assert seen["headers"]["Authorization"] == "Bearer sk-or-test"
    missing = OpenAICompatEndpoint(EndpointConfig(
        name="openrouter", kind="openai", base_url="http://x/v1",
        key_env_file=str(tmp_path / "absent.env"), key_var="OPENROUTER_API_KEY"))
    with pytest.raises(EndpointError) as exc:
        missing.complete(MESSAGES, model="m")
    assert exc.value.auth and "absent.env" in str(exc.value)


@pytest.mark.parametrize(("status", "refusal"), [
    (400, '{"error": "response_format is not supported"}'),
    (400, '{"error": {"message": "Model m does not support the requested response format."}}'),
    (503, '{"error": {"message": "Unavailable.", "type": "service_unavailable"}}')])
def test_a_refused_response_format_is_dropped_once(monkeypatch, status, refusal):
    """A backend that cannot do schema-constrained decoding says so in a field's name, in a
    gateway's own words, or in a 503 that names nothing: each gets one retry without the schema,
    adopted when it clears."""
    bodies = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        if "response_format" in json:
            return FakeResponse(status_code=status, text=refusal)
        return FakeResponse(payload={"choices": [{"message": {"content": '{"ok":1}'}}],
                                     "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    c = _oai().complete(MESSAGES, model="m", schema={"type": "object"})
    assert ["response_format" in b for b in bodies] == [True, False]
    assert c.text == '{"ok":1}'


def test_a_400_about_something_else_keeps_the_schema(monkeypatch):
    """The hint stays precise: a refusal naming neither the field nor its wording is the
    provider's real answer, and dropping the schema would only hide it."""
    bodies: list[dict] = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        return FakeResponse(400, text='{"error": {"message": "max_tokens is too large"}}')

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError):
        _oai().complete(MESSAGES, model="m", schema={"type": "object"})
    assert bodies and all("response_format" in b for b in bodies), bodies


def test_persistent_503_still_retryable(monkeypatch):
    """A genuine outage (503 even without response_format) must not be masked by the
    speculative degrade: it still surfaces retryable, after probing once without the schema
    on each of the three attempts."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(json)
        return FakeResponse(status_code=503, text="service_unavailable")

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError) as exc:
        _oai().complete(MESSAGES, model="m", schema={"type": "object"})
    assert exc.value.retryable
    assert len(calls) == 6           # 3 attempts × (with response_format, then without)


def test_402_retries_at_the_affordable_ceiling(monkeypatch):
    """A credit-metered provider answers 402 when the REQUESTED max_tokens costs more than the
    balance, and names the number that fits. The run is not out of credit, it asked for a
    ceiling it cannot pay for: one retry at the stated ceiling beats killing the turn."""
    bodies = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        if json.get("max_tokens", 0) > 9590:
            return FakeResponse(status_code=402, text=(
                '{"error":{"message":"This request requires more credits, or fewer '
                'max_tokens. You requested up to 16384 tokens, but can only afford 9590.",'
                '"code":402}}'))
        return FakeResponse(payload={"choices": [{"message": {"content": '{"ok":1}'}}],
                                     "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    c = _oai().complete(MESSAGES, model="m", max_tokens=16384)
    assert len(bodies) == 2, "expected exactly one degraded retry"
    assert bodies[0]["max_tokens"] == 16384 and bodies[1]["max_tokens"] == 9590
    assert c.text == '{"ok":1}'


def test_402_below_the_floor_is_not_retried(monkeypatch):
    """An affordable ceiling too small to carry an action is not worth a retry — the 402
    stands so failover (when configured) takes the turn instead of a useless stub reply."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    bodies = []

    def fake_post(url, json=None, headers=None, timeout=None):
        bodies.append(json)
        return FakeResponse(status_code=402, text=(
            '{"error":{"message":"You requested up to 16384 tokens, but can only afford 12.",'
            '"code":402}}'))

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError):
        _oai().complete(MESSAGES, model="m", max_tokens=16384)
    assert all(b["max_tokens"] == 16384 for b in bodies), "must not retry below the floor"


def test_402_without_an_affordable_number_is_untouched(monkeypatch):
    """A 402 that names no affordable ceiling (a genuinely empty balance) is left alone —
    there is nothing to degrade TO, and taking another number for one would mask a real
    out-of-credit."""
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(json)
        return FakeResponse(status_code=402, text='{"error":{"message":"Insufficient credits: '
                                                  'this request costs 2048."}}')

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError):
        _oai().complete(MESSAGES, model="m", max_tokens=16384)
    assert all(c["max_tokens"] == 16384 for c in calls)


def test_reasoning_fallback_on_empty_content(monkeypatch):
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {"content": "",
                                 "reasoning": 'thinking… the action is {"say":"s","kind":"finish"}'}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 9}}))
    c = _oai().complete(MESSAGES, model="m")
    assert '"kind":"finish"' in c.text  # reasoning text surfaced instead of empty content


def test_reasoning_content_fallback_on_empty_content(monkeypatch):
    """DeepSeek/vLLM/SGLang-style APIs put the scratchpad in `reasoning_content` (not
    `reasoning`) and can leave `content` empty — the answer JSON must still surface."""
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {"content": "",
                                 "reasoning_content": 'hm {"say":"s","kind":"finish"}'}}],
        "usage": {}}))
    c = _oai().complete(MESSAGES, model="m")
    assert '"kind":"finish"' in c.text


def test_refusal_field_promoted(monkeypatch):
    """The spec marks a structured-outputs decline with a `message.refusal` field (content null,
    finish_reason often just "stop"): it is promoted to stop_reason "refusal" with the prose in
    stop_details, so the engine meets a refusal and not an anonymous empty reply."""
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {"content": None, "refusal": "I can't help with that."},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 0}}))
    c = _oai().complete(MESSAGES, model="m")
    assert c.text == "" and c.stop_reason == "refusal"
    assert c.stop_details == {"explanation": "I can't help with that."}
    # a refusal field alongside REAL content is not a refusal — the answer wins
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {"content": "answer", "refusal": ""},
                     "finish_reason": "stop"}], "usage": {}}))
    c2 = _oai().complete(MESSAGES, model="m")
    assert c2.text == "answer" and c2.stop_reason == "stop" and c2.stop_details == {}


def test_content_filter_finish_reason_verbatim(monkeypatch):
    """finish_reason "content_filter" (the openai-vocabulary classifier decline) passes
    through verbatim — the ENGINE treats it as refusal-shaped (REFUSAL_STOPS), the adapter
    invents nothing."""
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}],
        "usage": {}}))
    c = _oai().complete(MESSAGES, model="m")
    assert c.text == "" and c.stop_reason == "content_filter" and c.stop_details == {}


def test_think_preamble_stripped(monkeypatch):
    """Hybrid-thinking models (qwen3/GLM via NanoGPT) inline `<think>…</think>` before the
    answer in `content`; the adapter drops closed think blocks so the action JSON parses.
    An UNCLOSED think block (cap hit mid-thought) stays untouched — visible, not vanished."""
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {
            "content": '<think>let me plan…\n{maybe}</think>\n{"say":"s","kind":"finish"}'}}],
        "usage": {}}))
    c = _oai().complete(MESSAGES, model="m")
    assert c.text == '{"say":"s","kind":"finish"}'
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(payload={
        "choices": [{"message": {"content": "<think>ran out of budget mid-thought"}}],
        "usage": {}}))
    c2 = _oai().complete(MESSAGES, model="m")
    assert "<think>" in c2.text  # unclosed block: kept as-is for the empty/retry path


def test_error_mapping(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    codes = iter([500, 500, 500])
    monkeypatch.setattr(oai_mod.httpx, "post",
                        lambda *a, **k: FakeResponse(status_code=next(codes), text="err"))
    with pytest.raises(EndpointError) as exc:
        _oai().complete(MESSAGES, model="m")
    assert exc.value.retryable
    monkeypatch.setattr(oai_mod.httpx, "post", lambda *a, **k: FakeResponse(status_code=401, text="no"))
    with pytest.raises(EndpointError) as exc:
        _oai().complete(MESSAGES, model="m")
    assert exc.value.auth


def test_malformed_json_on_200_is_retryable(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(1)
        return BrokenJSONResponse(text="<html>502 from a proxy</html>")

    monkeypatch.setattr(oai_mod.httpx, "post", fake_post)
    with pytest.raises(EndpointError) as exc:
        _oai().complete(MESSAGES, model="m")
    assert exc.value.retryable and len(calls) == 3        # went through the retry wrapper
    assert "unparseable JSON" in str(exc.value) and "502 from a proxy" in str(exc.value)
