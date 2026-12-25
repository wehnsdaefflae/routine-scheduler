"""Which routines' costs REGRESSED lately, and whose regression it is: the newest
`cost_trend_degraded` finding per subject, for the Stats page.

A subject is the event's `routine` as written: a slug, or EMPTY for a finding about the whole
host, which names the routine whose run read it in `detected_on`. The attribution (`scope`, the
fleet's numbers, the detail) is passed through as the run filed it. The fold is memoized on the
stream; the window is cut at every call, because it moves while the file stands still.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from rsched.config import ServerConfig
from rsched.core import memo
from rsched.core.stamps import instant
from rsched.health.stream import health_records, stream_path

#: The health event a run files at its end when its routine's last runs are clearly worse.
EVENT = "cost_trend_degraded"
#: How many days back a read looks, unless asked, and the most it may ask for.
DEFAULT_WINDOW_DAYS = 30
MAX_WINDOW_DAYS = 365

#: The event fields a row carries through unchanged — the attribution and the measured window.
_FIELDS = ("scope", "peers_compared", "peers_degraded", "fleet_share", "window",
           "turns_median_before", "turns_median_after", "volume_median_before",
           "volume_median_after", "fail_rate_before", "fail_rate_after")


def _latest(routines_home: Path) -> list[tuple[datetime, dict]]:
    """The newest filing per subject, newest first — the half that depends on the file alone.
    SHARED: treat the list and its records as immutable.
    """
    path = stream_path(routines_home)

    def fold() -> list[tuple[datetime, dict]]:
        newest: dict[str, tuple[datetime, dict]] = {}
        for rec in health_records(routines_home):
            if rec.get("event") != EVENT:
                continue
            when = instant(rec.get("ts"))
            subject = str(rec.get("routine") or "")
            if when is not None and (subject not in newest or when >= newest[subject][0]):
                newest[subject] = (when, rec)
        return sorted(newest.values(), key=lambda pair: pair[0], reverse=True)

    return memo.memoized_shared(f"cost-regressions:{path}", [path], fold)


def _row(rec: dict) -> dict:
    """The served row; `slug` is the routine whose per-run cost profile says what was compared —
    the subject, or the routine a host-wide finding was read on.
    """
    subject = str(rec.get("routine") or "")
    return {"subject": subject,
            "slug": subject or str(rec.get("detected_on") or ""),
            "ts": str(rec.get("ts") or ""), "run_id": str(rec.get("run_id") or ""),
            "detail": str(rec.get("detail") or ""),
            **{f: rec.get(f) for f in _FIELDS}}


def regressions(server: ServerConfig, *, days: int = DEFAULT_WINDOW_DAYS) -> dict:
    """`rows`: the latest finding per subject filed in the last `days`, newest first."""
    days = max(1, min(int(days), MAX_WINDOW_DAYS))
    since = datetime.now(UTC) - timedelta(days=days)
    rows = [_row(rec) for when, rec in _latest(server.routines_home) if when >= since]
    return {"window_days": days, "rows": rows}
