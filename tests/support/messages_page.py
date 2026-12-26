"""The maintenance record several browser tests of the Messages page read: a self-audit routine with
a report, a changelog and the report stream, and the page opened on all of it."""

from __future__ import annotations

from helpers import seed_reports
from ui_helpers import seed_report

REPORT = {
    "schema": 1, "run_id": "self-audit:20260716-200000",
    "generated": "2026-07-16T20:00:00+00:00",
    "since": {"commit": "abc1234f", "window": "2 runs"},
    "summary": "F1 is carried this run; D1 awaits you.",
    "findings": [{"id": "F1", "severity": "problem", "title": "The thing is broken",
                  "detail": "Blocked on D1.", "evidence": ["src/rsched/engine/loop/loop.py"]}],
    "decisions": [{"id": "D1", "status": "open", "title": "Pick a path",
                   "detail": "See F1 for the evidence.", "options": ["do it", "leave as-is"]}],
}

#: F7 stands only here, by prose; R1 by an explicit link. The second row spans several lines, which
#: a hand-appended changelog does.
CHANGELOG = (
    '{"ts": "2026-07-15T09:00:00+00:00", "commit": "aaaa1111", "run_id": "self-audit:1", '
    '"summary": "0.90.0 \\u2014 F7 fixed the older thing"}\n'
    '{\n  "ts": "2026-07-16T09:00:00+00:00",\n  "commit": "bbbb2222",\n'
    '  "run_id": "self-audit:2",\n  "items": ["R1"],\n'
    '  "summary": "0.91.0 \\u2014 the bug report is fixed"\n}\n'
)

#: A problem a routine RAISED: somebody still has to act on it.
BUG = {"id": "R1", "ts": "2026-07-14T08:00:00+00:00", "routine": "uir",
       "run_id": "uir:20260714-070000", "title": "A util blew up under the sandbox",
       "detail": "exit 2 creating its output dir"}

EVERYTHING = "?status=all&type=all"


def seed_record(ui, make_routine, *, report: dict | None = REPORT, changelog: str = CHANGELOG,
                rows=(BUG,)) -> None:
    """A REAL self-audit routine, because the page's message routes resolve it through the
    registry, with its report (None: it never wrote one), its changelog and the report stream."""
    make_routine(slug="self-audit")
    audit = ui.routines / "self-audit" / "audit"
    audit.mkdir(parents=True, exist_ok=True)
    if report is not None:
        seed_report(ui.routines, report)
    if changelog:
        (audit / "changelog.jsonl").write_text(changelog, encoding="utf-8")
    seed_reports(ui.routines, list(rows))


def open_messages(ui, page, query: str = EVERYTHING) -> None:
    """The Messages page, once its list has been read. Without a query it opens on the summaries."""
    page.goto(f"{ui.url}/#/messages{query}")
    page.wait_for_selector(".filterbar")
