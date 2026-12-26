"""Report-disposal loops: a run that owes replies, and the delivery that files its reports."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from helpers import bare_routine
from rsched.messages.inbox import drain_messages
from rsched.messages.reports.ledger import stamp_delivered


def disposal_loop(home: Path, slug: str, *, owed: list[str] | None = None):
    bare_routine(home, slug)
    return SimpleNamespace(ctx=SimpleNamespace(
        server=SimpleNamespace(routines_home=home), routine=SimpleNamespace(slug=slug),
        run_id=f"{slug}:20260915-120000", reports_open=list(owed or [])))


def deliver_reports(home: Path, slug: str) -> None:
    stamp_delivered(home, drain_messages(home / slug, home / "consumed"),
                    run_id=f"{slug}:20260915-130000")


# The names these builders had; an importer still using one moves to the name on the right.
_loop = disposal_loop
_deliver = deliver_reports
