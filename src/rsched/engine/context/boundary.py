"""Whether archiving the conversation's middle at a stage boundary pays for itself.

The size gate (`prompt/window.py`) compacts only near the window's end, which on a large window
is almost never, while a run re-reads every finished stage on every turn. So when a run reaches
a new stage, `assess` weighs one archive pass now against carrying the middle to the run's end.

Every guess errs toward not compacting: a pass takes the middle out of the prompt for good, a
cost no price captures.
"""

from __future__ import annotations

from .compaction import KEEP_HEAD_MSGS, KEEP_TAIL_MSGS, estimate_input_tokens, maybe_compact

# Prices in units of one uncached input token, at Anthropic's list ratios.
#: A token the provider serves from its cache.
CACHE_READ = 0.1
#: A token written into the cache.
CACHE_WRITE = 1.25
#: An output token.
OUTPUT = 5.0
#: How many times over a pass must repay itself within the horizon, which is itself a guess.
MARGIN = 2.0
#: What the archival call writes per token of middle it reads.
ARCHIVAL_OUTPUT_SHARE = 0.05


def assess(loop, size: int) -> tuple[str, dict]:
    """`(stage, economics)` when this turn is a stage boundary, else `("", {})`. The economics
    are `decide`'s, or empty where there is nothing to weigh.

    A boundary is the run reaching a stage it had not reached: the phase the engine stamps moved,
    or a stage joined the visited set (which also counts the phases a run records itself). The
    first call only learns where the run stands, so a leg's first turn is never one.
    """
    ctx = loop.ctx
    cov = ctx.stage_coverage()
    mark = (ctx.phase, tuple(cov["entered"]))
    last, loop._stage_mark = loop._stage_mark, mark
    if last is None or mark == last or not cov["declared"]:
        return "", {}
    moved = bool(ctx.phase) and ctx.phase != last[0]
    fresh = [name for name in mark[1] if name not in last[1]]
    if not (moved or fresh):  # the recipe lost a stage mid-run: nothing was reached
        return "", {}
    stage = ctx.phase if moved else fresh[0]
    if getattr(loop, "_archival", None) is not None:
        # One archive at a time: `archival.start` drops a second, so a pass now would elide a
        # middle that never reaches history/.
        return stage, {}
    messages = loop.messages
    _, info = maybe_compact(messages, loop.turn_records, 0)
    if info is None:          # no middle to archive: nothing to weigh
        return stage, {}
    return stage, decide(
        before=size, after=info["after_estimated_tokens"],
        middle=estimate_input_tokens(messages[KEEP_HEAD_MSGS:len(messages) - KEEP_TAIL_MSGS]),
        system=estimate_input_tokens(messages[:1]), horizon=_horizon(ctx, cov), usage=ctx.usage)


def _horizon(ctx, coverage: dict) -> float:
    """The turns the run still has: its turns per stage so far times the stages still ahead (the
    one just entered included), capped by the turn budget.
    """
    entered = len(coverage["entered"])
    horizon = ctx.turn / max(1, entered) * (len(coverage["declared"]) - entered + 1)
    turns_left = ctx.turns_remaining()
    return horizon if turns_left is None else min(horizon, turns_left)


def decide(*, before: int, after: int, middle: int, system: int, horizon: float,
           usage: dict) -> dict:
    """The breakeven test: compact when the pass repays itself `MARGIN` times within `horizon`.

        per turn = (before - after) x read
        cost     = (after - system) x (write - read)        the kept prefix, written once more
                   + middle x write                         the archival call reads the middle
                   + middle x ARCHIVAL_OUTPUT_SHARE x OUTPUT        and writes the history files

    The cache prices apply only once the provider has reported such traffic; until then a read
    and a write both cost a full token. Every figure comes back beside the verdict, so the
    transcript can say why a boundary compacted.
    """
    read = CACHE_READ if usage.get("cached_in") else 1.0
    write = CACHE_WRITE if usage.get("cache_write") else 1.0
    saving = before - after
    cost = (max(0, after - system) * max(0.0, write - read)
            + middle * write + middle * ARCHIVAL_OUTPUT_SHARE * OUTPUT)
    per_turn = saving * read
    out = {"saving_tokens": saving, "cost": round(cost), "per_turn": round(per_turn),
           "horizon_turns": round(horizon, 1)}
    if per_turn <= 0:
        return {**out, "breakeven_turns": None, "compact": False}
    breakeven = cost / per_turn
    return {**out, "breakeven_turns": round(breakeven, 1),
            "compact": breakeven * MARGIN <= horizon}
