"""When a run must stop, and how much is left: the ceilings a routine configures (`Budgets`) and
the stop conditions every run, resume window and child task is checked against (`BudgetLedger`).

The limits are pure. Live consumption stays on `RunContext` and is passed in as a `meter`
snapshot (`RunMetering.meter`), so it has one writer and a resume window is never counted twice.
Budgets are a runaway backstop, never a pace. A limit of -1 is unlimited.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The second and last warning line, as a fraction of the limit. Nothing comes between it and
#: the first: a warning repeated every turn becomes a pace runs converge on.
FINAL_WARN_AT = 0.95

#: The resources a child gets a share of; any other limit is copied to it unchanged.
CONSUMABLE = ("turns", "wall_clock", "tokens", "cost")
#: The least a child is handed, so a nearly spent parent still gives it a usable slice.
FLOOR = {"turns": 1, "wall_clock": 1, "tokens": 1000, "cost": 1}

#: `max_total_turns: 0` — derive the cap from `max_turns`. Zero total turns is no usable cap,
#: which leaves the value free to mean this.
DERIVE = 0

#: The derived run-spanning cap, in windows: the original leg plus two legitimate resumes. A
#: longer resume chain is a runaway.
TOTAL_TURN_MULTIPLE = 3


def total_turn_cap(max_turns: int, max_total_turns: int) -> int:
    """The effective `max_total_turns`: the configured value (-1 included), or on `DERIVE` a
    multiple of the window. An unlimited window derives an unlimited cap.
    """
    if max_total_turns != DERIVE:
        return max_total_turns
    return -1 if max_turns < 0 else max_turns * TOTAL_TURN_MULTIPLE


def _exhausted(resource: str, limit: float, window_limit: float) -> str:
    """What a run is told, and its finish summary quotes, about the budget that stopped it.

    The run-spanning cap names the window's ceiling beside its own (`window_limit`): after a
    resume the two differ, and a reader has to tell which one was crossed.
    """
    return {
        "turns": f"turn budget exhausted ({int(limit)})",
        "total_turns": (f"max_total_turns exhausted ({int(limit)} turns across all resume "
                        f"windows) — the run-spanning cap, not this window's max_turns "
                        f"({_ceiling(window_limit)})"),
        "wall_clock": f"wall-clock budget exhausted ({int(limit)} min)",
        "tokens": f"token budget exhausted ({int(limit)})",
        "cost": f"cost budget exhausted (${int(limit)})",
    }[resource]


def _left(resource: str, left: float, limit: float, window_limit: float) -> str:
    """What a run is told is left of a budget that crossed a warning line."""
    return {
        "turns": f"~{int(left)} turns left",
        "total_turns": (f"~{int(left)} turns left of max_total_turns ({int(limit)} across all "
                        f"resume windows; this window's max_turns is {_ceiling(window_limit)})"),
        "wall_clock": f"~{int(left)} minutes left",
        "tokens": f"~{int(left)} tokens left",
        "cost": f"~${round(left, 2)} of budget left",
    }[resource]


def _ceiling(limit: float) -> str:
    return "unlimited" if limit < 0 else f"{int(limit)}"


@dataclass(frozen=True)
class Budget:
    """One resource's stop condition: its `limit`, and the fraction of it at which to warn first.
    It never holds consumption; every method takes the current value.

    The resources, each limited in its own unit: `turns` (this window's), `total_turns` (across
    every resume window), `wall_clock` (minutes), `tokens` (in + out), `cost` (notional dollars).
    """

    resource: str
    limit: float = -1
    warn_at: float = 0.85

    @property
    def unlimited(self) -> bool:
        return self.limit < 0

    def exceeded(self, current: float) -> bool:
        return not self.unlimited and current >= self.limit

    def warn_line(self, current: float) -> float | None:
        """The highest warning line this reading has crossed, or None below the first. The line
        identifies the warning, so a caller can say each one once.
        """
        if self.unlimited:
            return None
        for line in (FINAL_WARN_AT, self.warn_at):
            if current >= line * self.limit:
                return line
        return None

    def left(self, current: float) -> float | None:
        """Amount remaining before the limit; None when unlimited."""
        return None if self.unlimited else max(0.0, self.limit - current)


@dataclass
class BudgetLedger:
    """A run's, a window's or a child's stop conditions, in the order they are checked. Every
    check takes a `meter` snapshot `{resource: current value}`.
    """

    budgets: list[Budget]

    def spent(self, meter: dict) -> dict | None:
        """The first exceeded budget as `{resource, limit, message}`, or None.

        `message` is for the model and the finish summary; the fields let the health stream and
        status.json record which budget ended a run without parsing it.
        """
        for b in self.budgets:
            if b.exceeded(meter.get(b.resource, 0)):
                return {"resource": b.resource, "limit": b.limit,
                        "message": _exhausted(b.resource, b.limit, self._window_limit())}
        return None

    def _window_limit(self) -> float:
        """The per-window turn ceiling, which the run-spanning cap's wording names beside its
        own; -1 when this ledger has none.
        """
        return next((b.limit for b in self.budgets if b.resource == "turns"), -1)

    def warnings(self, meter: dict) -> list[tuple[str, str]]:
        """Every budget past a warning line, in check order, as `(line id, text)`:
        `("turns@0.85", "~5 turns left")`. The text moves every turn, so only the id can tell a
        caller which crossing it has already announced.
        """
        out: list[tuple[str, str]] = []
        for b in self.budgets:
            current = meter.get(b.resource, 0)
            line = b.warn_line(current)
            left = b.left(current)
            if line is not None and left is not None:   # a warning line implies a finite limit
                out.append((f"{b.resource}@{line:g}",
                            _left(b.resource, left, b.limit, self._window_limit())))
        return out

    def remaining(self, resource: str, meter: dict) -> float | None:
        """What is left of one resource; None when it is unlimited or not in this ledger."""
        for b in self.budgets:
            if b.resource == resource:
                return b.left(meter.get(resource, 0))
        return None

    def allocate(self, meter: dict, *, fraction: float = 0.5,
                 overrides: dict[str, float] | None = None) -> BudgetLedger:
        """A child's ledger: `fraction` of what this one has left of each consumable resource,
        never under its floor. Unlimited stays unlimited and any other limit is copied.
        `overrides` pins a resource to an absolute limit.
        """
        overrides = overrides or {}
        out: list[Budget] = []
        for b in self.budgets:
            if b.resource in overrides:
                out.append(Budget(b.resource, float(overrides[b.resource]), b.warn_at))
            elif b.resource in CONSUMABLE and not b.unlimited:
                left = b.left(meter.get(b.resource, 0)) or 0.0
                limit = max(FLOOR[b.resource], int(left * fraction))
                out.append(Budget(b.resource, limit, b.warn_at))
            else:
                out.append(Budget(b.resource, b.limit, b.warn_at))
        return BudgetLedger(out)


@dataclass
class Budgets:
    """A run's ceilings under the names `routine.yaml` gives them. The stop conditions among them
    are read through `ledger()`; `max_child_runs`, `max_child_depth` and `ask_timeout_min` are
    structural limits, checked where a child is started or a question asked.
    """

    max_turns: int              # bounds ONE resume window
    max_wall_clock_min: int
    max_total_tokens: int
    max_child_runs: int
    max_child_depth: int
    ask_timeout_min: int
    max_cost: int = -1          # whole dollars of notional spend (endpoints/usage.dollars_spent)
    max_total_turns: int = -1   # across every resume window, already resolved: never DERIVE

    @classmethod
    def from_config(cls, budgets: dict) -> Budgets:
        """A routine's configured numbers as this run's ceilings: the one place the run-spanning
        cap is resolved.
        """
        resolved = dict(budgets)
        resolved["max_total_turns"] = total_turn_cap(
            int(resolved.get("max_turns", 0)), int(resolved.get("max_total_turns", DERIVE)))
        return cls(**resolved)

    def ledger(self) -> BudgetLedger:
        """The stop conditions among these ceilings, in the order they are checked."""
        return BudgetLedger([
            Budget("turns", self.max_turns),
            Budget("total_turns", self.max_total_turns),
            Budget("wall_clock", self.max_wall_clock_min),
            Budget("tokens", self.max_total_tokens),
            Budget("cost", self.max_cost),
        ])
