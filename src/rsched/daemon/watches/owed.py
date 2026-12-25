"""The daily owed-work sweep: brings back work and answers that nothing else would (what counts is
`readmodels/owed_work`'s and `scheduling/answer_pickup`'s judgement).

What a routine or a waiting answer owes is filed as a health event, one row per routine per day;
the latch is read back off the stream, so a restart does not file it again. What needs the
operator's decision becomes one card, withdrawn at the first sweep that finds it settled.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.config import ServerConfig
from rsched.fleet import lanes
from rsched.health.log import filed_within, log_health_event
from rsched.messages import pending, proofcheck
from rsched.readmodels import owed_work
from rsched.scheduling import answer_pickup

from .cadence import Daily

if TYPE_CHECKING:
    from rsched.daemon.scheduler import Scheduler

log = logging.getLogger("rsched.daemon")

#: How long an ANSWER may wait with no run that will ever read it before it is filed. The
#: Decisions page says so at once; this reminds of one nobody went back to look at.
UNDELIVERED_DAYS = 1

#: The hours one filed row speaks for its routine.
_LATCH_HOURS = 24


class OwedWatch:
    """The daemon's owed-work check, once a day."""

    def __init__(self, server: ServerConfig, scheduler: Scheduler | None = None) -> None:
        self.server = server
        self.scheduler = scheduler   # its fire tables + runner say who reads a waiting answer
        self._due = Daily()

    async def tick(self) -> None:
        """Once a day, in a thread: the sweep reads every routine. Never raises."""
        today = self._due.take()
        if today is None:
            return
        try:
            await asyncio.to_thread(self.check, today)
        except Exception:
            log.exception("owed-watch: the daily check raised")

    def check(self, today: date) -> None:
        """The whole sweep, for the day `today`."""
        home = self.server.routines_home
        if not home.is_dir():
            return
        self._file_overdue(home, today)
        self._file_unowned(home, today)
        self._file_owed_to_operator(home, today)
        self._file_undelivered(home)
        moved = proofcheck.sweep_home(home)     # an answer whose authorized work never landed
        if moved:
            log.info("owed-watch: %d decision proof(s) moved state", moved)

    def _file_overdue(self, home: Path, today: date) -> None:
        """`obligation_overdue` for each routine that keeps leaving its own obligations open."""
        for slug, owed in owed_work.overdue(home, today).items():
            if filed_within(home, "obligation_overdue", slug, _LATCH_HOURS):
                continue
            detail = "; ".join(f"{o['id']} open {o['days']} days: {o.get('text', '')}"
                               + (f" (last left: {o['remains']})" if o.get("remains") else "")
                               for o in owed)
            log_health_event(home, "obligation_overdue", routine=slug, run_id="",
                             detail=detail, obligations=len(owed))

    def _file_unowned(self, home: Path, today: date) -> None:
        """One card per report nobody owns: the operator routes it to a routine or closes it."""
        found = owed_work.unowned(home, today)
        live = {f["report"] for f in found}
        for rec in pending.load_all(home):
            if (rec.get("kind") == owed_work.UNOWNED_KIND
                    and (rec.get("fields") or {}).get("report") not in live):
                pending.drop(home, rec["id"])
        for f in found:
            pending.queue(self.server, kind=owed_work.UNOWNED_KIND, routine=f["from"], run_id="",
                          fields=f,
                          summary=(f"{f['report']} has had no owner for {f['days']} days: "
                                   f"{f['title']}"))

    def _file_owed_to_operator(self, home: Path, today: date) -> None:
        """One card per obligation that waits on the operator: he says it is done, drops it, or
        keeps it (web/pending/api_owed_obligation.py).
        """
        owed = owed_work.waiting_on_operator(home, today)
        live = {owed_work.card_key(ob) for ob in owed}
        for rec in pending.load_all(home):
            if (rec.get("kind") == owed_work.OWED_KIND
                    and owed_work.card_key(rec.get("fields") or {}) not in live):
                pending.drop(home, rec["id"])
        for ob in owed:
            fields = {k: ob.get(k, "") for k in ("routine", "id", "from_run", "text", "quote",
                                                 "remains", "since", "waits_since", "days")}
            pending.queue(self.server, kind=owed_work.OWED_KIND, routine=ob["routine"], run_id="",
                          fields=fields,
                          summary=f"{ob['routine']} waits on you for {ob['id']}: "
                                  f"{ob.get('remains') or ob.get('text', '')}")

    def _file_undelivered(self, home: Path) -> None:
        """`answer_undelivered` for each routine or conversation holding an answer that no run
        will read and that has waited past UNDELIVERED_DAYS.
        """
        sched = self.scheduler
        if sched is None:
            return
        lane_of = lanes.scheduled_lane_by_member(home)
        cutoff = time.time() - UNDELIVERED_DAYS * 86400
        stuck: dict[str, list[str]] = {}
        for waiting in answer_pickup.waiting_answers(self.server):
            if waiting["since"] > cutoff:
                continue
            pick = answer_pickup.pickup_of(
                self.server, waiting["home"], waiting["slug"], next_fires=sched.next_fires,
                lane_next_fires=sched.lane_next_fires, is_active=sched.runner.is_active,
                lane_of=lane_of, held=waiting["held"])
            if pick and pick["state"] == "never":
                stuck.setdefault(waiting["slug"], []).append(f"{waiting['qid']} ({pick['why']})")
        for slug, qids in stuck.items():
            if filed_within(home, "answer_undelivered", slug, _LATCH_HOURS):
                continue
            log_health_event(home, "answer_undelivered", routine=slug, run_id="",
                             detail="no run will read: " + "; ".join(qids)
                             + " — deliver or settle it on the Decisions page",
                             answers=len(qids))
