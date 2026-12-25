"""What a run has consumed, read against its budget ledger: the metering half of `RunContext`.

Consumption has one writer, the context; the limits and every comparison against them belong to
the ledger. This mixin is the seam between the two.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.endpoints.usage import dollars_spent

if TYPE_CHECKING:
    from .ledger import Budgets


class RunMetering:
    """Live consumption against the budget ledger. Mixed into `RunContext`, never built alone."""

    # What RunContext supplies.
    turn: int
    budget_base_turn: int
    usage: dict
    budgets: Budgets
    _budget_warned: set
    if TYPE_CHECKING:
        def elapsed_s(self) -> float: ...

    def meter(self) -> dict:
        """What this run has consumed of each budgeted resource, in that limit's own unit. `turns`
        counts this resume window only, `total_turns` every one of them.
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
        """The next budget warning this run has not been given yet, or None.

        Each line is announced once per resource: it is the run's cue to finish deliberately, and
        repeating it every turn would turn the backstop into a countdown.
        """
        for line, text in self.budgets.ledger().warnings(self.meter()):
            if line not in self._budget_warned:
                self._budget_warned.add(line)
                return text
        return None

    def _remaining(self, resource: str) -> int | None:
        left = self.budgets.ledger().remaining(resource, self.meter())
        return None if left is None else int(left)

    def tokens_remaining(self) -> int | None:
        """Tokens left in the budget; None = unlimited."""
        return self._remaining("tokens")

    def turns_remaining(self) -> int | None:
        """Turns left in this resume window; None = unlimited."""
        return self._remaining("turns")
