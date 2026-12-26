"""A thread whose prompt is over its model's window before the first turn is HARD-COMPACTED at boot:
the middle is dropped until it fits, the opening task and the recent turns stay, and the run starts
with the loss stated to it, to the reader and to the health record. The check never stops a boot
(D223)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.prompt.floor import _NOTE_TOKENS
from rsched.engine.prompt.floor import check as floor_check
from rsched.health.vocab import EVENTS


def _events(home) -> list[dict]:
    path = home / ".control" / "health-events.jsonl"
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


class _Transcript:
    """Keeps what the engine wrote, which is what both pages draw."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def event(self, kind: str, payload: dict) -> None:
        self.events.append((kind, payload))

    def injections(self) -> list[dict]:
        return [p for k, p in self.events if k == "user_injection"]


def _loop(tmp_path, *, window: int, messages: list[dict], turns: int = 0):
    """A loop-shaped stand-in: the registry answers with a model of `window` tokens."""
    (tmp_path / ".control").mkdir()
    ref = SimpleNamespace(endpoint="ep", model="m", name="m", context_tokens=window,
                          max_tokens=0, multimodal=False)
    ctx = SimpleNamespace(
        routine=SimpleNamespace(dir=tmp_path / "r", slug="victim", models={}, efforts={}),
        server=SimpleNamespace(routines_home=tmp_path),
        registry=SimpleNamespace(for_model=lambda *_a, **_k: (SimpleNamespace(), ref)),
        transcript=_Transcript(), run_id="victim:20261111-140004", depth=0)
    records = [{"turn": n, "kind": "util", "brief": f"call {n}", "say": f"step {n}"}
               for n in range(1, turns + 1)]
    return SimpleNamespace(ctx=ctx, messages=messages, turn_records=records, resume=False)


def _thread(n: int, chars: int) -> list[dict]:
    """A replayed conversation: a system message, then `n` turn messages of `chars` each."""
    return [{"role": "system", "content": "S" * chars},
            *({"role": "assistant" if i % 2 else "user", "content": f"m{i} " * (chars // 4)}
              for i in range(n))]


def _fresh_boot(system_chars: int) -> list[dict]:
    """The composed system prompt and the kickoff, and no middle."""
    return [{"role": "system", "content": "S" * system_chars},
            {"role": "user", "content": "go" * 200}]


def test_the_middle_is_dropped_so_the_thread_fits(tmp_path):
    """What keeps a thread answerable stays as it was."""
    loop = _loop(tmp_path, window=32_768, messages=_thread(60, 3_000), turns=60)
    head, tail = loop.messages[:6], loop.messages[-24:]
    before = len(loop.messages)

    info = floor_check(loop)

    assert info is not None and info["elided_messages"] > 0
    assert len(loop.messages) < before
    assert info["after_tokens"] < info["floor_tokens"]
    assert info["fits"] is True
    assert loop.messages[:6] == head
    assert loop.messages[-25:-1] == tail
    assert "CONTEXT COMPACTED" in loop.messages[6]["content"]


def test_the_loss_is_stated_in_the_prompt_and_on_the_conversation_surface(tmp_path):
    """In the same words: how much is gone, for which window, and where it can still be read."""
    loop = _loop(tmp_path, window=32_768, messages=_thread(60, 3_000), turns=60)

    info = floor_check(loop)

    note = loop.messages[-1]
    assert note["role"] == "user" and note["content"].startswith("ENGINE NOTE: ")
    text = note["content"]
    assert "HARD COMPACTION BEFORE TURN ONE" in text
    assert f"{info['elided_messages']} messages are no longer in your context" in text
    assert "32,768-token window" in text
    assert "transcript.jsonl" in text
    injected = loop.ctx.transcript.injections()
    assert len(injected) == 1
    assert injected[0]["source"] == "engine"
    assert injected[0]["text"] == text.removeprefix("ENGINE NOTE: ")


def test_the_event_records_what_the_compaction_did(tmp_path):
    """As fields, so how often and by how much can be filtered on."""
    loop = _loop(tmp_path, window=32_768, messages=_thread(60, 3_000), turns=60)

    floor_check(loop)

    rows = [e for e in _events(tmp_path) if e["event"] == "prompt_floor_over_window"]
    assert len(rows) == 1
    row = rows[0]
    assert row["routine"] == "victim" and row["run_id"] == "victim:20261111-140004"
    assert row["window_tokens"] == 32_768
    assert row["floor_tokens"] > 32_768
    assert row["after_tokens"] < row["floor_tokens"]
    assert row["elided_messages"] > 0
    assert row["fits"] is True
    assert "hard-compacted" in row["detail"] and "32,768" in row["detail"]


def test_oversized_bodies_are_trimmed_when_there_is_no_middle(tmp_path):
    """A short thread loses the inside of its big messages, with a visible marker."""
    messages = [{"role": "system", "content": "S" * 1_000},
                {"role": "user", "content": "go"},
                {"role": "user", "content": "O" * 150_000},
                {"role": "user", "content": "P" * 150_000}]
    loop = _loop(tmp_path, window=32_768, messages=messages)

    info = floor_check(loop)

    assert info["elided_messages"] == 0 and info["clamped_messages"] > 0
    assert info["fits"] is True
    assert "elided by window clamp" in loop.messages[2]["content"]
    assert "oversized message bodies were truncated" in loop.messages[-1]["content"]


def test_a_floor_nothing_can_shrink_is_recorded_and_said_without_looping(tmp_path):
    """The system prompt is never touched, so a fresh boot over the window cannot be made to fit. The
    fit ran, the run starts all the same, and the note says so once."""
    loop = _loop(tmp_path, window=32_768, messages=_fresh_boot(200_000))

    info = floor_check(loop)

    assert info["fits"] is False
    assert info["elided_messages"] == 0 and info["clamped_messages"] == 0
    assert info["target_tokens"] < info["window_tokens"]
    assert info["after_tokens"] == info["floor_tokens"]
    assert "It still does not fit" in loop.messages[-1]["content"]
    assert "the opening prompt alone is over the window" in loop.messages[-1]["content"]
    row = next(e for e in _events(tmp_path) if e["event"] == "prompt_floor_over_window")
    assert row["fits"] is False
    assert "still over the window afterwards" in row["detail"]


def test_the_statement_is_budgeted_for_so_the_compaction_is_not_undone(tmp_path):
    """The note is part of the prompt it was fitted for."""
    loop = _loop(tmp_path, window=32_768, messages=_thread(60, 3_000), turns=60)

    info = floor_check(loop)

    assert info["target_tokens"] <= info["window_tokens"] - _NOTE_TOKENS
    assert estimate_input_tokens(loop.messages) <= info["window_tokens"]


def test_a_prompt_that_fits_is_left_exactly_as_it_was(tmp_path):
    """Every ordinary run: no compaction, no note, no event."""
    loop = _loop(tmp_path, window=200_000, messages=_thread(40, 2_000), turns=40)
    before = [dict(m) for m in loop.messages]

    assert floor_check(loop) is None
    assert loop.messages == before
    assert loop.ctx.transcript.injections() == []
    assert _events(tmp_path) == []


def test_a_window_the_registry_cannot_answer_changes_nothing(tmp_path):
    """Shrinking on a figure nobody could resolve would destroy context for no reason."""
    loop = _loop(tmp_path, window=0, messages=_thread(60, 3_000), turns=60)
    before = [dict(m) for m in loop.messages]

    def boom(*_a, **_k):
        raise RuntimeError("no such role")

    loop.ctx.registry = SimpleNamespace(for_model=boom)
    assert floor_check(loop) is None
    assert loop.messages == before
    assert _events(tmp_path) == []


def test_the_check_never_raises_whatever_it_is_handed(tmp_path):
    """It runs inside boot, where a raise would be the reason a run never starts."""
    assert floor_check(SimpleNamespace(ctx=None, messages=None)) is None
    assert floor_check(SimpleNamespace()) is None
    assert floor_check(SimpleNamespace(ctx=SimpleNamespace(), messages=[{"content": "x"}])) is None


def test_the_event_is_in_the_documented_vocabulary():
    """And described as the compaction it is."""
    assert "prompt_floor_over_window" in EVENTS
    assert "hard compaction" in EVENTS["prompt_floor_over_window"].doc
