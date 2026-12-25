"""A run's budget as it is reported: status.json's `budgets` block, the finished window's record,
and what the run itself is told each turn.

`max_turns` bounds one resume WINDOW, because a resumed leg gets a working budget and not a spent
one, while status.json's `turn` counts the whole run. So every surface names the window beside
the count. All of them render one reading (`budget_block`), which is why the prompt cannot
contradict status.json.
"""

from __future__ import annotations


def status_budgets(*, turn: int, base_turn: int, max_turns: int, max_total_turns: int,
                   turns_left: float | None, wall_left_min: float | None,
                   spent: dict | None, legs: list[dict] | None = None) -> dict:
    """status.json's `budgets` block, where `window_turns + turns_left == max_turns` holds on its
    face. A remainder of None is an unlimited budget.

    `legs` carries the windows of the legs before this one, oldest first: this block replaces the
    file's previous one, so a ceiling the earlier work ran under would otherwise be lost.
    """
    return {
        **({"legs": [dict(leg) for leg in legs]} if legs else {}),
        "turns_left": None if turns_left is None else int(turns_left),
        "total_turns": int(turn),
        # the turn a resume re-based the window at; 0 = never resumed
        "base_turn": int(base_turn),
        "window_turns": int(turn) - int(base_turn),
        "max_turns": int(max_turns),
        "max_total_turns": int(max_total_turns),
        "wall_clock_left_s": None if wall_left_min is None else int(wall_left_min * 60),
        # which budget stopped the run: a token or cost cap cannot be told from the counts above
        "spent": spent,
    }


def budget_block(ctx) -> dict:
    """This run's budget block, the one reading status.json and the per-turn tail share."""
    ledger, meter = ctx.budgets.ledger(), ctx.meter()
    return status_budgets(
        turn=ctx.turn, base_turn=ctx.budget_base_turn, max_turns=ctx.budgets.max_turns,
        max_total_turns=ctx.budgets.max_total_turns,
        turns_left=ledger.remaining("turns", meter),
        wall_left_min=ledger.remaining("wall_clock", meter), spent=ledger.spent(meter),
        legs=ctx.prior_legs)


def finished_window(ctx, *, kind: str, status: str, spent: dict | None) -> dict:
    """The active window frozen at the finish boundary, before the review leg and the close-out
    spend anything more.

    `spent` is the budget that armed the reserved finish turn, never a guess from the final
    remainder. A null wall limit is an unlimited one.
    """
    b = ctx.budgets
    return {
        "kind": kind,
        "status": status,
        "base_turn": ctx.budget_base_turn,
        "window_turns": ctx.turn - ctx.budget_base_turn,
        "max_turns": b.max_turns,
        "max_total_turns": b.max_total_turns,
        "wall_limit_s": b.max_wall_clock_min * 60 if b.max_wall_clock_min >= 0 else None,
        "elapsed_s": round(ctx.elapsed_s(), 3),
        "budget_stop": {"resource": spent["resource"], "limit": spent["limit"]} if spent else None,
    }


def budget_left(block: dict, *, wall_ceiling_min: int, token_ceiling: int,
                tokens_left: int | None) -> str:
    """What is left, as a fact for the observation tail; "" when nothing is limited.

    Remainders beside their ceilings and nothing else: the text is paid on every turn, so an
    unlimited axis prints nothing, and it asks for nothing (`converge` does, once per line). A
    resumed leg is told its window was re-based.
    """
    parts: list[str] = []
    if block["turns_left"] is not None and block["max_turns"] >= 0:
        turns = f"{block['turns_left']} of {block['max_turns']} turns"
        if block["base_turn"]:
            turns += f" (this resume window, re-based at turn {block['base_turn']})"
        parts.append(turns)
    if block["wall_clock_left_s"] is not None and wall_ceiling_min >= 0:
        parts.append(f"{block['wall_clock_left_s'] // 60} of {wall_ceiling_min} min")
    if tokens_left is not None and token_ceiling >= 0:
        parts.append(f"{tokens_left:,} of {token_ceiling:,} tokens")
    return f"\n[BUDGET LEFT: {' · '.join(parts)}]" if parts else ""


def budget_tail(ctx) -> str:
    """The BUDGET LEFT line of this turn's observation tail."""
    b = ctx.budgets
    return budget_left(budget_block(ctx), wall_ceiling_min=b.max_wall_clock_min,
                       token_ceiling=b.max_total_tokens, tokens_left=ctx.tokens_remaining())


def converge(warning: str) -> str:
    """What a run is told when a budget crosses a warning line: an event, said once."""
    return (f"\n[BUDGET: {warning} — converge DELIBERATELY now: reach a point worth handing "
            "over, then finish with an authored summary — the engine records it in "
            "LEDGER.md. Once the budget is spent you get exactly ONE turn, and it can only be "
            "a finish.]")
