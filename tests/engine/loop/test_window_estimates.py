"""The token arithmetic of the context window: what a model's input may hold beside its output
reservation and the action schema, how a message list is estimated, and the last-resort clamp that
forces one under the ceiling without touching the system prompt."""

import json
from types import SimpleNamespace

from rsched.engine.context.compaction import (
    clamp_to_cap,
    estimate_input_tokens,
    input_cap_tokens,
    window_ceiling_tokens,
)
from rsched.engine.prompt.window import reserved_tokens


def test_input_cap_reserves_output_room_on_small_window():
    for cached in (False, True):
        assert input_cap_tokens(65536, 16384, cached=cached) + 16384 <= 65536
    assert input_cap_tokens(65536, 16384, cached=True) == 49152


def test_input_cap_large_window():
    assert input_cap_tokens(200000, 16384, cached=False) == 120000
    assert input_cap_tokens(200000, 16384, cached=True) == 160000


def test_input_cap_never_negative():
    assert input_cap_tokens(10000, 100000, cached=False) == 0


def test_window_ceiling_reserves_output():
    assert window_ceiling_tokens(65536, 16384) == 49152


def test_estimator_accounts_for_unicode_framing_and_media():
    english = [{"role": "user", "content": "a" * 100}]
    unicode = [{"role": "user", "content": "界" * 100}]
    assert estimate_input_tokens(unicode) > estimate_input_tokens(english)
    assert estimate_input_tokens([{"role": "user", "content": ""}]) > 0
    assert estimate_input_tokens([{**english[0], "media": [{}]}]) > estimate_input_tokens(english)


def test_clamp_forces_short_conversation_floor_under_ceiling():
    for text in ("x" * 9000, "界" * 9000, '{"key":123},' * 900):
        messages = [{"role": "user", "content": text} for _ in range(30)]
        assert estimate_input_tokens(messages) > 49152
        info = clamp_to_cap(messages, 65536, 16384)
        assert info and info["clamped_messages"] > 0
        assert estimate_input_tokens(messages) <= 49152
        assert info["after_estimated_tokens"] <= info["ceiling_tokens"]
        assert len(messages) == 30
        assert any("window clamp" in m["content"] for m in messages)


def test_clamp_never_touches_the_composed_system_prompt():
    """Message 0 is the composed system prompt — the recipe's contract, CAPABILITIES, the
    state digest — and it is the largest body in every real run (~90 KB against the 8 KB
    observation cap). Ordering the cut by size alone would truncate the contract first and
    rewrite the cached prefix from byte zero every turn."""
    messages = [{"role": "system", "content": "S" * 90_000}]
    messages += [{"role": "user", "content": "x" * 9000} for _ in range(29)]
    info = clamp_to_cap(messages, 65536, 16384)
    assert info and info["clamped_messages"] > 0
    assert messages[0]["content"] == "S" * 90_000
    assert "window clamp" not in messages[0]["content"]
    assert any("window clamp" in m["content"] for m in messages[1:])


def test_clamp_noop_when_already_under_ceiling():
    messages = [{"role": "user", "content": "x" * 500} for _ in range(30)]
    assert clamp_to_cap(messages, 65536, 16384) is None
    assert all(len(m["content"]) == 500 for m in messages)


def test_clamp_leaves_small_bodies_alone_when_it_cannot_help():
    messages = [{"role": "user", "content": "x" * 100} for _ in range(50)]
    assert clamp_to_cap(messages, 1000, 0) is None


def test_schema_tokens_are_reserved_separately():
    schema = {"description": "structured action " * 1000}
    loop = SimpleNamespace(action_schema=schema, _schema_off=False)
    ref = SimpleNamespace(max_tokens=16384)
    reserve = reserved_tokens(loop, ref)
    assert reserve > ref.max_tokens
    messages = [{"role": "system", "content": "prompt"},
                {"role": "user", "content": "observation " * 30000}]
    clamp_to_cap(messages, 65536, reserve)
    schema_estimate = estimate_input_tokens([{"content": json.dumps(schema, ensure_ascii=False)}])
    assert estimate_input_tokens(messages) + schema_estimate + ref.max_tokens <= 65536
    loop._schema_off = True
    assert reserved_tokens(loop, ref) == ref.max_tokens
