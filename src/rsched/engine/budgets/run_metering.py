"""What a run has CONSUMED, read against its budget ledger — the metering half of RunContext.

Consumption is single-writer and lives on the context (`turn`, `usage`, the wall clock); the
LEDGER (`engine/budgets/budgets_config.py`) owns the limits and every comparison against them. This
module is the seam between the two, and it moved out of `run_context.py` when that file hit its
size ceiling (F1063 step 3): metering is read and changed with the ledger, while the rest of the
context is identity, paths and collaborators.

A mixin rather than a free function so every documented call form — `ctx.meter()`,
`ctx.budget_spent()`, `ctx.budget_warning()`, `ctx.tokens_remaining()`, `ctx.turns_remaining()`
— keeps working byte for byte at its 13 call sites across the engine. The fields it reads are
declared on `RunContext` itself, so mypy still checks the pair.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rsched.endpoints.usage import dollars_spent

if TYPE_CHECKING:
    from .budgets_config import Budgets


class RunMetering:
    """Live consumption against the budget ledger. Mixed into `RunContext`, never built alone."""

    # Declared on RunContext (the dataclass); named here so this file reads as a contract.
    turn: int
    budget_base_turn: int
    usage: dict
    budgets: Budgets
    _budget_warned: set

    def elapsed_s(self) -> float:  # pragma: no cover - RunContext's own implementation
        raise NotImplementedError

    def meter(self) -> dict:
        """A snapshot of live consumption per budgeted resource, in each limit's own unit —
        the input to every ledger check. Consumption lives HERE (single writer), never in the
        ledger. `turns` is window-scoped (a resume gets a fresh window via budget_base_turn);
        `total_turns` is cumulative; `cost` is NOTIONAL $ (endpoints/usage.dollars_spent, F758).
        """
        return {
            "turns": self.turn - self.budget_base_turn,
            "total_turns": self.turn,
            "wall_clock": self.elapsed_s() / 60.0,
            "tokens": self.usage["in"] + self.usage["out"],
            "cost": dollars_spent(self.usage),
        }

    def budget_spent(self) -> dict | None:
        """The budget that stopped this run: `{resource, limit, message}`, or None."""
        return self.budgets.ledger().spent(self.meter())

    def budget_warning(self) -> str | None:
        """The next budget warning this run has not been given yet — its cue to wind down
        DELIBERATELY (record, then an authored finish) instead of meeting the spent budget
        mid-work. None once every crossed line has been said.

        A budget warning is an EVENT, not a state — repeating it makes the backstop a
        countdown. Each line (85%, then 95%, per resource) is announced exactly once.
        """
        for line, text in self.budgets.ledger().warnings(self.meter()):
            if line not in self._budget_warned:
                self._budget_warned.add(line)
                return text
        return None

    def _remaining(self, resource: str) -> int | None:
        left: Any = self.budgets.ledger().remaining(resource, self.meter())
        return None if left is None else int(left)

    def tokens_remaining(self) -> int | None:
        """Tokens left in the budget; None = unlimited."""
        return self._remaining("tokens")

    def turns_remaining(self) -> int | None:
        """Turns left in this leg's budget window; None = unlimited."""
        return self._remaining("turns")
