"""Notices that the library moved with no writer to gate it — a sync pull, a hand edit, a restored
bundle — by comparing its git HEAD with the last one seen, kept on disk.

A move is checked for documents that no longer parse (`library_doc_unreadable`, once per HEAD
however often the daemon restarts) and for routines it broke (`library_drift`). The first HEAD an
instance ever sees is only recorded: there is nothing to have drifted from.
"""

from __future__ import annotations

import asyncio
import logging
import re

from rsched.config import ServerConfig
from rsched.core.paths import atomic_write_json, read_json
from rsched.health.log import log_health_event
from rsched.lint.reads import library_problems

from . import library_drift, library_git
from .cadence import Interval

log = logging.getLogger("rsched.library_watch")

#: The verdicts `lint/workflows.lint_workflow_py` returns, alone, for a file it could not READ.
#: Every other problem it reports is style: the Library tab's business, not the fleet's.
_UNREADABLE_RE = re.compile(r"invalid Python \(|no `META = \{\.\.\.\}` dict literal found"
                            r"|is not a plain literal")

#: The last HEAD seen, its subject, and the documents that did not parse at it.
_MARKER = ".control/library-head.json"

#: How often HEAD is read. Each read is a fork, and the library moves a few times a day.
CHECK_EVERY_S = 60.0

#: How often the open drift cards are re-checked while the library stands still.
SWEEP_EVERY_S = 600.0


class LibraryWatch:
    """Notice that the library moved, and say what and whom it broke."""

    def __init__(self, server: ServerConfig) -> None:
        self.server = server
        self._seen: str | None = None
        self._check_due = Interval(CHECK_EVERY_S)
        self._sweep_due = Interval(SWEEP_EVERY_S)

    async def tick(self) -> None:
        """The scheduler's entry: a check every CHECK_EVERY_S, in a thread. Never raises."""
        if not self._check_due.take():
            return
        try:
            await asyncio.to_thread(self.check)
        except Exception:
            log.exception("library watch tick failed")

    def check(self) -> None:
        """Compare HEAD with the last one seen and act on a change; sweep the cards otherwise."""
        repo = self.server.libraries_home
        head = library_git.head(repo)
        if not head:
            return
        marker = self.server.routines_home / _MARKER
        saved = read_json(marker)
        saved = saved if isinstance(saved, dict) else {}
        prev = self._seen if self._seen is not None else str(saved.get("head") or "")
        self._seen = head
        if head == prev:
            if self._sweep_due.take() and self.server.routines_home.is_dir():
                library_drift.sweep(self.server)
            return
        broken = self._unreadable()
        if broken and broken != saved.get("unreadable"):
            self._report_unreadable(head, broken)
        atomic_write_json(marker, {"head": head, "subject": library_git.subject(repo, head),
                                   **({"unreadable": broken} if broken else {})})
        if prev:
            self._sweep_due.restart()       # the reconcile retires closed cards as well
            library_drift.reconcile(self.server, head, prev)

    def _unreadable(self) -> list[str]:
        """The library documents that no longer parse, as `"<file>: <first problem>"`, sorted."""
        try:
            verdicts = library_problems(self.server.libraries_home)
        except Exception:        # a linter that cannot run must not stop the drift check
            log.exception("library watch: the lint pass raised")
            return []
        return sorted(f"{name}: {problems[0]}" for name, problems in verdicts.items()
                      if problems and _UNREADABLE_RE.search(problems[0]))

    def _report_unreadable(self, head: str, broken: list[str]) -> None:
        """File the unreadable documents as one fact about the instance: whatever is materialized
        from them fails for everyone.
        """
        log_health_event(self.server.routines_home, "library_doc_unreadable",
                         routine="(library)", run_id="",
                         detail=f"{len(broken)} library document(s) do not parse at {head[:8]}"
                                f" — {'; '.join(broken)}",
                         docs=len(broken))
        log.error("library documents do not parse: %s", "; ".join(broken))
