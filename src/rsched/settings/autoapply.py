"""The AUTONOMOUS apply queue — a `config_patch` the routine's config dial permits without a
click, spooled for the config-writing half to apply.

A run is a subprocess and never writes config: every config write goes through the web layer's
one validated writer. So the ask seam records a durable REQUEST here and the daemon drains it on
the following tick, through an applier the web layer injects. The dial is judged at the ask, and
again by the applier before it writes — the boundary. A refused or failed request becomes an
ordinary decision card, never a silent drop: a change that neither applied nor asked must not be.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from rsched.core import spool
from rsched.core.ids import now_iso
from rsched.core.paths import read_json

log = logging.getLogger("rsched.settings.autoapply")

#: The spool family under `<routines_home>/.control/`, and the entry prefix (queue-ordered).
FAMILY = "auto-apply"
PREFIX = "aa"
#: Per-routine cap. A run that files one of these per turn is a defect in that run, not a
#: reason to fill the disk; past the cap the ask falls back to an ordinary decision card.
MAX_PENDING = 32


def pending(routines_home: Path, slug: str) -> list[Path]:
    """Undrained requests for one routine, oldest first (chrono names sort in queue order)."""
    return spool.pending(routines_home, FAMILY, slug, PREFIX)


def slugs_with_pending(routines_home: Path) -> list[str]:
    """Every routine with an undrained request — what the drain iterates."""
    return spool.slugs_with(routines_home, FAMILY, PREFIX)


def queue(routines_home: Path, slug: str, *, patch: dict[str, Any], level: str,
          qid: str, run_id: str, question: str) -> Path | None:
    """Record one autonomous-apply request, or None when the spool is full.

    `qid` and `question` ride along because a REFUSED request still owes the operator the
    decision card the ask would have filed — the drainer files it under the same qid, so the
    run's own record of what it asked still matches what the page shows.
    """
    if len(pending(routines_home, slug)) >= MAX_PENDING:
        log.warning("auto-apply spool full for %s (%d) — the ask stays a decision card",
                    slug, MAX_PENDING)
        return None
    return spool.write(routines_home, FAMILY, slug,
                       {"slug": slug, "patch": dict(patch), "level": level, "qid": qid,
                        "run_id": run_id, "question": question, "ts": now_iso()},
                       prefix=PREFIX)


def read_request(path: Path) -> dict:
    """One request record ({} when the file is gone or unreadable — a drain never raises)."""
    rec = read_json(path)
    return rec if isinstance(rec, dict) else {}
