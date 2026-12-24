"""The health stream on disk (`.control/health-events.jsonl`): where it is, its ONE parser,
and the windowed read every fold cuts from.

A window is a question about the clock as much as about the file. So the half that depends on
the file alone — the parse, and each row's stamp read as an instant — is memoized on the
file's stat fingerprint, and the window itself is cut at every call over that shared list: it
moves while the file stands still. Stamps compare as instants, never as text, because the
writer stamps the host's local time with its offset.
"""

from __future__ import annotations

from collections.abc import Container
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rsched.core import memo
from rsched.core.paths import read_jsonl
from rsched.core.stamps import instant

HEALTH_EVENTS_FILE = "health-events.jsonl"

#: How far back a fold looks by default. A week covers every routine's own cadence, which is
#: the point: a row is evidence only against the schedule that should have fired it.
DEFAULT_WINDOW_DAYS = 7
MAX_WINDOW_DAYS = 90


def stream_path(routines_home: Path) -> Path:
    return Path(routines_home) / ".control" / HEALTH_EVENTS_FILE


def health_records(routines_home: Path) -> list[dict]:
    """Every event, oldest first; a missing file is empty and an unparseable line is skipped.
    The list is SHARED between callers — treat it and its records as immutable.
    """
    path = stream_path(routines_home)
    return memo.memoized_shared(f"health-stream:{path}", [path], lambda: read_jsonl(path))


def stamped(routines_home: Path) -> list[tuple[datetime, dict]]:
    """Every event paired with its stamp as an instant, in file order. A row whose stamp names
    no instant can sit inside no window and is left out. SHARED like `health_records`.
    """
    path = stream_path(routines_home)

    def pair() -> list[tuple[datetime, dict]]:
        rows = ((instant(rec.get("ts")), rec) for rec in health_records(routines_home))
        return [(when, rec) for when, rec in rows if when is not None]

    return memo.memoized_shared(f"health-stamped:{path}", [path], pair)


def clamp_days(days: int) -> int:
    """`days` held to the window a fold may be asked for."""
    return max(1, min(int(days), MAX_WINDOW_DAYS))


def since(days: int) -> datetime:
    """The instant a window of `days` opens at, as of now."""
    return datetime.now(UTC) - timedelta(days=days)


def window(routines_home: Path, events: Container[str],
           opened: datetime) -> list[tuple[datetime, dict]]:
    """The stamped rows of the named `events` at or after `opened`, in file order."""
    return [(when, rec) for when, rec in stamped(routines_home)
            if rec.get("event") in events and when >= opened]
