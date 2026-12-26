"""A home of routines that report to one another, each through the `report` action its runs use."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from helpers import bare_routine
from report_loops import report_loop
from rsched.engine.actions.outbound import handle_report
from rsched.messages.inbox import drain_messages
from rsched.messages.reports.ledger import read_reports, reports_path, stamp_delivered
from rsched.readmodels.items import index

#: Who triages, who mends utils, and who only finds things: three ends a report can have.
TRIAGE, MENDER, FINDER = "self-audit", "global-utils-review", "freelance-radar"


class ReportFleet:
    """The three routines above under one home. A report's id is the order it was filed in."""

    def __init__(self, tmp_path: Path) -> None:
        self._loops: dict[str, SimpleNamespace] = {}
        for slug in (TRIAGE, MENDER, FINDER):
            self._loops[slug], self.home = report_loop(tmp_path, slug=slug,
                                                       run_id=f"{slug}:20260915-120000")

    def loop(self, slug: str) -> SimpleNamespace:
        """The run of `slug` that files its reports."""
        return self._loops[slug]

    def add(self, slug: str, text: str = "") -> Path:
        """Another routine, whose routine.yaml holds `text`."""
        routine_dir = bare_routine(self.home, slug)
        if text:
            (routine_dir / "routine.yaml").write_text(text, encoding="utf-8")
        return routine_dir

    def report(self, sender: str, title: str = "a finding", **action: object) -> dict:
        """What the sender's run observes after filing one report."""
        return handle_report(self._loops[sender], {"title": title, **action})

    def read_inbox(self, slug: str) -> list[dict]:
        """The next run of `slug` takes its messages. What it now owes a reply is open to it."""
        messages = drain_messages(self.home / slug, self.home / ".consumed")
        self._loops[slug].ctx.reports_open += stamp_delivered(
            self.home, messages, run_id=f"{slug}:20260915-130000")
        return messages

    def rows(self) -> dict[str, dict]:
        """The ledger, by report id."""
        return {row["id"]: row for row in read_reports(reports_path(self.home))}

    def items(self) -> dict[str, dict]:
        """The rows the Items page shows, by id."""
        return {i["id"]: i for i in index._build(self.home / TRIAGE, self.home)["items"]}

    def status(self, *ids: str) -> list[str]:
        """Where each of these reports stands."""
        shown = self.items()
        return [shown[i]["status"] for i in ids]
