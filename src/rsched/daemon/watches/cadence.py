"""How often a watch really looks. The scheduler offers every watch a turn each few seconds; one of
these clocks says whether the turn is taken. Both live in memory, so a new process always looks.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from time import monotonic


class Interval:
    """Due at once, then again only after `seconds`."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._last: float | None = None

    def take(self) -> bool:
        """Whether the turn is due; a due turn is taken, so the wait starts over."""
        if self._last is not None and monotonic() - self._last < self.seconds:
            return False
        self.restart()
        return True

    def restart(self) -> None:
        """Start the wait over: the work was just done on another path."""
        self._last = monotonic()


class Daily:
    """Due once per UTC day."""

    def __init__(self) -> None:
        self._taken: date | None = None

    def take(self) -> date | None:
        """Today, when today's turn is still open (it is then taken); None otherwise."""
        today = datetime.now(UTC).date()
        if self._taken == today:
            return None
        self._taken = today
        return today
