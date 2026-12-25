"""The one writer of the item records (`rsched/items/records.py`): it observes self-audit's
`report.json` whenever the file changes, so no finding or decision it ever carried can vanish.

A row that left the report while live is filed as `item_dropped_live`: the index keeps such an
item, but only self-audit can put the row back in its own ledger.
"""

from __future__ import annotations

import asyncio
import logging

from rsched.config import ServerConfig
from rsched.core.paths import read_json
from rsched.health.log import log_health_event
from rsched.items.records import SELF_AUDIT_SLUG, observe

log = logging.getLogger("rsched.daemon")


class ItemRecordWatch:
    """Observe self-audit's report.json whenever its stat changes."""

    def __init__(self, server: ServerConfig) -> None:
        self.server = server
        self._stat: tuple[int, int] | None = None

    async def tick(self) -> None:
        """One check, in a thread: the report is a large JSON file. Never raises."""
        try:
            await asyncio.to_thread(self.check)
        except Exception:
            log.exception("item-record-watch: observing report.json raised")

    def check(self) -> list[str]:
        """Record what a changed report holds; the ids of live items it lost, each filed."""
        home = self.server.routines_home
        path = home / SELF_AUDIT_SLUG / "audit" / "report.json"
        try:
            st = path.stat()
        except OSError:
            return []
        stat = (st.st_mtime_ns, st.st_size)
        if stat == self._stat:
            return []
        report = read_json(path)
        if not isinstance(report, dict):
            return []       # mid-write or hand-broken: the unkept stat makes the next tick retry
        self._stat = stat
        dropped = observe(home, report)
        if dropped:
            log_health_event(home, "item_dropped_live", routine=SELF_AUDIT_SLUG,
                             run_id=str(report.get("run_id") or ""), items=",".join(dropped),
                             detail=f"report.json was rewritten without {', '.join(dropped)} "
                                    "while each was open or in_progress; the item index keeps "
                                    "them live — restore their rows with a real status")
            log.warning("item-record-watch: live items left report.json: %s", dropped)
        return dropped
