"""Making the turn FIT — the model's window, the token calibration and the archive pass.

From turn one on, the only prompt module allowed to rewrite the message list (`floor` does so
before the first request): the composed prompt is a CACHING CONTRACT — appended-to, never
mutated — and compaction is a sanctioned exception. Every gate sizes in the engine's ESTIMATED
tokens, against the window restated in that currency. A run never stalls on compaction: the
middle is elided behind a deterministic digest and archived off the hot path. Recovery from a
provider's overflow refusal builds on this (`engine/models/overflow.py`).
"""

from __future__ import annotations

import dataclasses
import json
from typing import NamedTuple

from rsched.config.models import ModelRef
from rsched.engine.context import boundary, contractnote
from rsched.engine.context.compaction import (
    KEEP_HEAD_MSGS,
    KEEP_TAIL_MSGS,
    clamp_to_cap,
    estimate_input_tokens,
    input_cap_tokens,
    maybe_compact,
    window_ceiling_tokens,
)
from rsched.engine.loop import archival, enginenote, hold
from rsched.engine.loop.historyarchive import archival_fits

from . import segments

#: How close to the HARD ceiling still leaves a turn of slack. Below this the fraction is
#: binding and a deferred turn is free; above it the ceiling is, and the warning is skipped.
_EVICT_WARN_HEADROOM = 0.9

#: The measured estimate→provider ratio is clamped to this band. Below 1.0 there is nothing
#: to correct — an estimate that runs HEAVY already keeps the prompt inside the window, and
#: acting on it would compact later than the gate intends. Above 2.0 the reading is not a
#: tokenizer difference any more but a measurement fault, and a run must not shrink its own
#: window to a third on one bad sample.
_RATIO_BOUNDS = (1.0, 2.0)

#: Only a prompt already occupying this much of the window calibrates: the provider's request
#: framing is a roughly FIXED gap, so `reported / estimate` explodes on a short prompt.
_CALIBRATE_ABOVE = 0.2

#: A prompt eating more than this share of the remaining token BUDGET per turn is archived too,
#: floored so a small prompt near budget exhaustion does not thrash.
_BUDGET_SHARE, _BUDGET_CAP_FLOOR = 0.10, 10_000.0

#: Anti-thrash: head and tail are incompressible, so a middle this small, or this little growth
#: since the last pass, cannot win another one.
_MIN_MIDDLE_MSGS, _MIN_GROWTH_TOKENS = 8, 5_000


class _Pass(NamedTuple):
    """One archive pass as decided: the size above which the middle goes, and the stage
    boundary that anticipated it, if one did — kept whole when the pass is deferred a turn.
    """

    cap: float
    anticipated: str
    economics: dict


def override_window(loop, ref: ModelRef) -> ModelRef:
    """`ref` under this run's corrected view of its window, when the overflow guard shrank it.

    Every turn re-picks the ref from the registry, which still carries the catalog's figure, so
    the correction is re-applied here rather than by mutating shared registry state.
    """
    overrides = getattr(loop, "_window_overrides", None)
    shrunk = overrides.get((ref.endpoint, ref.model)) if overrides else None
    if shrunk and shrunk < ref.context_tokens:
        return dataclasses.replace(ref, context_tokens=shrunk)
    return ref


def schema_tokens(loop) -> int:
    """The action schema's own cost. It travels BESIDE the message list — the provider counts
    it in the prompt, an estimate of `loop.messages` never sees it; 0 once the grammar is shed.
    """
    schema = getattr(loop, "action_schema", None)
    if not schema or getattr(loop, "_schema_off", False):
        return 0
    return estimate_input_tokens([{"content": json.dumps(schema, ensure_ascii=False)}])


def reserved_tokens(loop, ref: ModelRef) -> int:
    """What the window owes besides the messages: the model's output and the action schema."""
    return ref.max_tokens + schema_tokens(loop)


def note_prompt_size(loop, ref: ModelRef, usage: dict | None) -> None:
    """Calibrate this run's token ESTIMATE against what the provider just counted, and record
    the same prompt's segment breakdown, before anything appends.

    The estimate is a packing guess; when it runs light the compaction gate never fires and the
    turn dies at the provider instead. The schema is subtracted (the provider counted it, the
    message list does not carry it); `ref.max_tokens` is NOT — an output reservation is not part
    of the prompt. Run-local, not per-model: the ratio mostly measures how this CONTENT packs,
    and every completion re-measures it.
    """
    segments.note(loop)
    reported = sum(int((usage or {}).get(k) or 0) for k in ("in", "cached_in", "cache_write"))
    if reported <= 0:
        return
    estimate = estimate_input_tokens(loop.messages)
    if estimate <= 0 or estimate < _CALIBRATE_ABOVE * ref.context_tokens:
        return
    low, high = _RATIO_BOUNDS
    ratio = (reported - schema_tokens(loop)) / estimate
    loop._token_ratio = min(max(ratio, low), high)


def _calibrated_window(loop, ref: ModelRef) -> ModelRef:
    """`ref` with its window restated in ESTIMATE tokens — the currency every gate below
    compares against.
    """
    ratio = getattr(loop, "_token_ratio", 1.0)
    if ratio <= 1.0:
        return ref
    return dataclasses.replace(ref, context_tokens=int(ref.context_tokens / ratio))


def compact_if_needed(loop, endpoint, ref: ModelRef) -> None:
    """Keep the next prompt inside the model's window.

    First ARCHIVE the middle if it has grown past the gate, then ENFORCE the hard window ceiling
    as a last resort — archiving cannot shrink the incompressible head and tail. The clamp trims
    oversized bodies in place with a visible marker; the full text stays in the transcript.
    """
    window = ref.context_tokens
    ref = _calibrated_window(loop, ref)
    _archive_if_needed(loop, endpoint, ref)
    clamped = clamp_to_cap(loop.messages, ref.context_tokens, reserved_tokens(loop, ref))
    if clamped:
        loop.ctx.transcript.event("compaction", {"clamp": clamped})
        loop._last_compact_after = estimate_input_tokens(loop.messages)
        if contractnote.cut(loop.messages):
            loop._contract_cut_at = window


def _warn_before_eviction(loop, size: float, ref: ModelRef) -> bool:
    """Give the run ONE turn to move what matters into a durable store before the middle goes.

    Retention is positional, so a fact in the middle survives only in `history/`. Returns True
    when the archive should wait a turn; the caller keeps the pass as OWED so the next turn
    takes it under the cap that decided it.

    Skipped when the hard CEILING (not the fraction) binds: then there is no turn of slack, and
    a warning that overflowed the window would cost the turns it protects. Once per guard scope,
    across a resume too: the note is marked `evict_warning` and `rebuild` reads it back.
    """
    if loop._evict_warned:
        return False
    ceiling = window_ceiling_tokens(ref.context_tokens, reserved_tokens(loop, ref))
    if size > ceiling * _EVICT_WARN_HEADROOM:
        return False            # no slack: the ceiling is binding, archive now
    loop._evict_warned = True
    enginenote.append(loop,
        "the middle of this conversation is about to be ARCHIVED — the first "
        f"{KEEP_HEAD_MSGS} and last {KEEP_TAIL_MSGS} messages stay, everything between them "
        "moves to on-disk history you would have to go looking for. Retention is positional, "
        "not semantic: it does not know what mattered.\n"
        "You have this turn. Anything in the middle worth keeping — a finding, a value you "
        "will need again, a dead end worth not repeating, a decision and why — put it in a "
        "durable store NOW: a `note` (free, rides any action) or a memory_write. Then carry "
        "on; the archive happens on your next turn either way.",
        evict_warning=True)
    return True


def rebuild(loop, events: list[dict]) -> None:
    """The guard scope's resume seed: an eviction warning already given in it stays given."""
    loop._evict_warned = any(ev.get("type") == "user_injection"
                             and (ev.get("payload") or {}).get("evict_warning")
                             for ev in events)


def _pick_archival_model(loop, middle: list[dict], endpoint, ref: ModelRef,
                         cinfo: dict) -> tuple[object, ModelRef] | None:
    """The (endpoint, ref) that will archive this middle, or None when nothing can hold it.

    ONE fit test decides every candidate: `archival_fits`, which reserves the archival prompt,
    the history schema and the model's own output.

    Order: the configured compaction model when it fits (it was chosen on purpose), then the
    tool-call model (machine work belongs on the cheaper tier), then the main model. Every
    rejection is named in `cinfo` so the transcript says which model was skipped and why.
    """
    ctx = loop.ctx
    candidates = []
    dedicated = ctx.server.compaction_model
    if dedicated:
        try:
            d_endpoint, d_ref = ctx.registry.for_name(dedicated, ctx.server.compaction_effort)
            if d_ref.name != dedicated:
                cinfo["archival_selection_fallback"] = (
                    f"{dedicated}: unavailable; catalog fallback {d_ref.name}")
            candidates.append((d_endpoint, d_ref))
        except Exception as exc:
            cinfo["archival_selection_fallback"] = (
                f"{dedicated}: unavailable ({exc}); using Automatic")
    try:
        candidates.append(ctx.registry.for_model(
            "tool_call", ctx.routine.models, ctx.routine.efforts))
    except Exception as exc:
        # Reported like the dedicated model's failure above, `; `-joined onto the same key.
        prior = cinfo.get("archival_selection_fallback")
        note = f"tool_call: unavailable ({exc})"
        cinfo["archival_selection_fallback"] = f"{prior}; {note}" if prior else note
    candidates.append((endpoint, ref))
    declined: list[str] = []
    for c_endpoint, c_ref in ((e, _calibrated_window(loop, r)) for e, r in candidates):
        if archival_fits(middle, c_ref):
            if dedicated:
                cinfo["archival_model"] = c_ref.name or c_ref.model
            if declined:
                cinfo["archival_selection_fallback"] = (
                    "; ".join(declined) + f" — archiving on {c_ref.name or c_ref.model}")
            return c_endpoint, c_ref
        declined.append(f"{c_ref.name or c_ref.model}: the archival request does not fit "
                        f"its {c_ref.context_tokens:,}-token window")
    cinfo["archival_skipped"] = (
        f"the middle is ~{estimate_input_tokens(middle):,} estimated tokens and no available "
        f"model can archive it ({'; '.join(declined)}) — the deterministic digest stands "
        "alone for these turns")
    return None


def _pass_due(loop, ref: ModelRef, size: int) -> _Pass:
    """The archive pass this turn is held to: the lowest of the context cap, the budget cap, a
    stage boundary's verdict and a pass the eviction warning deferred.
    """
    ctx = loop.ctx
    # Compact later once the provider demonstrably serves from cache (compacting invalidates
    # it), earlier when every turn re-reads at full price. The cap reserves the model's OUTPUT
    # too: prompt and requested output count against ONE window.
    cap = input_cap_tokens(ref.context_tokens, reserved_tokens(loop, ref),
                           cached=bool(ctx.usage.get("cached_in")))
    remaining = ctx.tokens_remaining()   # None = unlimited: only the context cap applies
    if remaining is not None:
        cap = min(cap, max(_BUDGET_CAP_FLOOR, _BUDGET_SHARE * remaining))
    # At a STAGE BOUNDARY the pass is taken whatever the size gate says, when archiving now
    # costs less than carrying the finished stage to the end.
    anticipated, economics = boundary.assess(loop, size)
    if economics.get("compact"):
        cap = 0.0
    # A deferred pass is owed now, under the cap that decided it: the run was told the archive
    # happens next turn either way. getattr: a loop that never deferred one owes none.
    if (owed := getattr(loop, "_evict_owed", None)) is not None:
        loop._evict_owed = None
        cap = min(cap, owed[0])
        anticipated, economics = anticipated or owed[1], economics or owed[2]
    return _Pass(cap, anticipated, economics)


def _archive_if_needed(loop, endpoint, ref: ModelRef) -> None:
    """When the prompt exceeds the gate, elide the middle behind the deterministic one-line
    digest and hand the same middle to `archival.start`, which builds the navigable on-disk
    history off the hot path and announces it when it lands.

    The digest is a PLACEHOLDER until then, and what the run keeps if the archival degrades.
    Does NOT guarantee the result clears the window — that is the caller's clamp.
    """
    size = estimate_input_tokens(loop.messages)
    due = _pass_due(loop, ref, size)
    middle_n = len(loop.messages) - KEEP_HEAD_MSGS - KEEP_TAIL_MSGS
    if size <= due.cap or middle_n <= 0:
        return
    if middle_n < _MIN_MIDDLE_MSGS or size < loop._last_compact_after + _MIN_GROWTH_TOKENS:
        return
    if _warn_before_eviction(loop, size, ref):
        loop._evict_owed = due   # one turn to externalize what matters; the pass waits for it
        return
    middle = loop.messages[KEEP_HEAD_MSGS:len(loop.messages) - KEEP_TAIL_MSGS]
    turn = max((r["turn"] for r in loop.turn_records), default=0)
    loop.messages, cinfo = maybe_compact(loop.messages, loop.turn_records, due.cap)
    if cinfo is None:
        return
    picked = _pick_archival_model(loop, middle, endpoint, ref, cinfo)
    if picked is None:
        # No candidate's window holds the archival request; posting anyway buys a refusal, so
        # the deterministic digest stands and the transcript says why.
        cinfo["archival"] = "skipped"
    else:
        archival.start(loop, middle, *picked, turn)
        cinfo["archival"] = "background"
    # This pass calls no model: the archival's spend is booked on the turn the archive lands.
    loop._last_compact_after = estimate_input_tokens(loop.messages)
    # `anticipated` and `economics` tell a boundary pass from a forced one in the transcript.
    loop.ctx.transcript.event(
        "compaction", {**cinfo, **({"anticipated": due.anticipated} if due.anticipated else {}),
                       **({"economics": due.economics} if due.economics else {})})
    hold.after_compaction(loop, cinfo)
