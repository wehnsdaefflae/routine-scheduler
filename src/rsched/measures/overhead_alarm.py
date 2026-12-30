"""The process-overhead invariant's PUSH half: `process_overhead_high`, filed at a run's end —
the one moment the routine's median can move, because that is when its own record lands in the
usage stream. The row names the median, the runs it was taken over and the bar.

AT MOST ONCE PER DAY per routine, and the latch is the health STREAM itself: a run end has no
long-lived object to latch on, and an in-memory latch would re-file the fleet after every
restart. Best-effort like every run-end telemetry write: it never raises into a finished run.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rsched.health import stream
from rsched.health.log import log_health_event

from . import overhead_reading

EVENT = "process_overhead_high"
#: One row per routine per day while the condition holds — so the event is STANDING on the
#: health fold: a row count means days over the bar, not occurrences.
LATCH_HOURS = 24

log = logging.getLogger("rsched.overhead")


def filed_recently(routines_home: Path, slug: str, now: datetime | None = None) -> bool:
    """Was `EVENT` filed for `slug` inside the latch window? The newest row that names an instant
    decides. Read from the stream, so a restart remembers it; a stream that cannot be read is
    empty, so the event is filed again rather than lost.
    """
    cutoff = (now or datetime.now(UTC)) - timedelta(hours=LATCH_HOURS)
    for when, rec in reversed(stream.stamped(Path(routines_home))):
        if rec.get("event") == EVENT and str(rec.get("routine") or "") == slug:
            return when >= cutoff
    return False


def file_if_high(routines_home: Path, slug: str, run_id: str,
                 routine_dir: Path | None = None) -> bool:
    """File `EVENT` when `slug`'s reading — over its runs of the CURRENT recipe — is over the bar
    and nothing was filed today. Returns whether a row was filed.
    """
    try:
        r = overhead_reading.reading(Path(routines_home), slug, routine_dir)
        if r is None or not r["over"] or filed_recently(routines_home, slug):
            return False
        # The sentence may ask for a REVISION because the share charges only what a revision
        # could remove: what a run does by rule is in its denominator, out of its numerator.
        log_health_event(Path(routines_home), EVENT, routine=slug, run_id=run_id,
                         detail=overhead_reading.describe(r) + " — revise the recipe so its "
                         "runs stop keeping records the task does not need (the finish, the "
                         "outcome script, recipe-ordered stage reads and a tool call whose "
                         "non-zero exit its own docstring declares informational are already "
                         "excluded: what is over the bar is discretionary)",
                         median=r["median"], threshold=r["threshold"],
                         runs=[x["run_id"] for x in r["runs"]])
    except Exception:  # telemetry must never break a finished run — but leave a breadcrumb
        log.warning("run-end telemetry failed (process overhead)", exc_info=True)
        return False
    return True
