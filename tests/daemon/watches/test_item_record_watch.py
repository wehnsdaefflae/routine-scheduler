"""The daemon observes self-audit's report whenever the file changes, and files the loss of a live item."""

from __future__ import annotations

from types import SimpleNamespace

from helpers import health_events
from item_home import item_home, report, row
from rsched.core.paths import atomic_write_json
from rsched.daemon.watches import item_records
from rsched.items.records import SELF_AUDIT_SLUG


def test_a_changed_report_is_observed_and_a_live_loss_is_filed(tmp_path, monkeypatch):
    """Each version once. One that cannot be read is tried again at the next tick."""
    home = item_home(tmp_path)
    path = home / SELF_AUDIT_SLUG / "audit" / "report.json"
    observed: list[dict] = []
    real = item_records.observe
    monkeypatch.setattr(item_records, "observe",
                        lambda h, rep: observed.append(rep) or real(h, rep))
    watch = item_records.ItemRecordWatch(SimpleNamespace(routines_home=home))
    assert watch.check() == []                       # there is no report yet
    first, second = report(row("F445", "in_progress")), report(row("F447"), row("F448"))
    atomic_write_json(path, first)
    assert (watch.check(), watch.check()) == ([], [])
    path.write_text("{ half", encoding="utf-8")
    assert watch.check() == []
    atomic_write_json(path, second)
    assert watch.check() == ["F445"]
    assert observed == [first, second]
    [event] = health_events(home, event="item_dropped_live")
    assert (event["routine"], event["items"]) == (SELF_AUDIT_SLUG, "F445")
