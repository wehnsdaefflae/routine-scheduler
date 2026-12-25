"""The prompt BY SEGMENT — what each turn's window is spent on.

The always-on sections are the composer's own `(name, text)` tuples (harness, schema, example,
workflow, instruction, capabilities, digest, messages, reports); the two segments that grow are
`history`, what the model itself said, and `observations`, what the engine handed back.
DIAGNOSTIC ONLY: the composed prompt is a caching contract, so every function here READS the
section tuples and the message list as sent and writes nothing but its own dict
(`tests/engine/prompt/test_prompt_segments.py` holds that to byte identity). The unit is the
engine's own estimate, the currency every window gate compares in.
"""

from __future__ import annotations

from rsched.engine.context.compaction import estimate_input_tokens
from rsched.engine.loop.run_context import RunContext

from . import capture

#: The message roles the prompt GROWS by, named as the breakdown reports them. The system
#: message is measured section by section instead, so it is never counted here a second time.
#: Public because the run view serves the TEXT of exactly these segments and must agree.
GROWN_SEGMENTS = {"assistant": "history", "user": "observations"}


def of_sections(sections: list[tuple[str, str]]) -> dict[str, int]:
    """The always-on prompt's size by SECTION, in prompt order.

    Measuring the composer's own tuples is the one segmentation that cannot disagree with what
    is actually sent.
    """
    return {name: estimate_input_tokens([{"content": text}]) for name, text in sections}


def note_sections(ctx: RunContext,
                  sections: list[tuple[str, str]]) -> tuple[dict[str, int], dict[str, int]]:
    """Boot's one call over the composed sections: measure them twice and record their text.

    Returns `(chars, tokens)` — the run record's unit and the window's — and captures the texts
    once for this leg. All three readings come from the SAME tuple list, so the stored text and
    the counts can never describe different prompts.
    """
    capture.write(ctx.run_dir, sections)
    return {name: len(text) for name, text in sections}, of_sections(sections)


def measure(loop, sections: dict[str, int] | None = None) -> dict[str, int]:
    """This turn's breakdown: the always-on sections, then the two segments that grow.

    The section sizes are boot's (the always-on prompt is re-sent verbatim); the grown segments
    are re-measured from `loop.messages` as just sent. Returns a fresh dict.
    """
    grown: dict[str, list[dict]] = {name: [] for name in GROWN_SEGMENTS.values()}
    for msg in loop.messages:
        segment = GROWN_SEGMENTS.get(msg.get("role", ""))
        if segment is not None:
            grown[segment].append(msg)
    sizes = dict(sections or {})
    sizes.update({name: estimate_input_tokens(msgs) for name, msgs in grown.items()})
    return sizes


def note(loop) -> None:
    """Record this turn's breakdown on the run context, leaving the prompt untouched.

    Best-effort: a diagnostic may never fail a turn, and a loop may have no run context.
    """
    ctx = getattr(loop, "ctx", None)
    if ctx is None:
        return
    sections = ctx.prompt_segments
    ctx.prompt_segments = measure(loop, {k: v for k, v in sections.items()
                                         if k not in GROWN_SEGMENTS.values()})
