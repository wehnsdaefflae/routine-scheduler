"""The context the gate's check kit is handed, at a fixed moment, and the last ok run it compares
with."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

NOW = datetime(2026, 9, 29, 9, 0, tzinfo=UTC)


def kit_context(tmp_path, checks, *, last_ok=None, routine="me") -> dict:
    """The routine `routine` in `tmp_path/routine`, asking `checks` at `NOW`."""
    return {"version": 2, "routine": routine, "routine_dir": str(tmp_path / "routine"),
            "routines_home": str(tmp_path), "now": NOW.isoformat(), "last_ok": last_ok,
            "checks": checks}


def ok_since(hours, fingerprints=None) -> dict:
    """An ok run that started this many hours before `NOW`."""
    return {"run_id": "me:x", "started": (NOW - timedelta(hours=hours)).isoformat(),
            "fingerprints": fingerprints or {}}


def one(result) -> dict:
    """The only check's row of an evaluation."""
    assert len(result["checks"]) == 1
    return result["checks"][0]
