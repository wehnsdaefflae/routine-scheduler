"""A report on the hook stream: the hook is the record, `reports.jsonl` is its projection and can
be rebuilt from it, and every later fact about a report is its own row."""

from __future__ import annotations

import pytest

from rsched.hooks import store as hookstore
from rsched.messages.reports import ledger
from rsched.messages.reports.disposal import Disposal


@pytest.fixture
def home(tmp_path):
    """An instance's routines home."""
    d = tmp_path / "routines"
    (d / ".control").mkdir(parents=True)
    return d


def _file(home, **kw):
    kw.setdefault("routine", "builder")
    kw.setdefault("run_id", "builder:1")
    filed = ledger.file_report(home, **kw)
    assert filed is not None
    return filed[1]


def test_a_filed_report_is_one_hook_and_its_ledger_row_is_that_hooks_projection(home):
    """Two writers can disagree; a writer and a projection of it cannot."""
    rid = _file(home, title="the gate reds on main", detail="see run X", target="self-audit")
    [row] = hookstore.read_hooks(home)
    assert (row.id, row.source, row.trigger) == (rid, "report", {"kind": "send"})
    assert (row.addressee, row.delivery, row.disposition) == (
        "routine:self-audit", "next_prompt", "open")
    assert row.payload["title"] == "the gate reds on main"
    assert row.origin == {"routine": "builder", "run_id": "builder:1"}
    assert ledger.read_reports(ledger.reports_path(home)) == [ledger.ledger_row(row)]


def test_an_unaddressed_report_is_addressed_to_triage(home):
    """"I cannot name the owner" is an addressee, so triage is a state a report can be routed
    from."""
    _file(home, title="odd log line")
    assert hookstore.read_hooks(home)[0].addressee == "triage"


def test_a_filing_delivers_one_message_naming_its_sender(home):
    """The target's next run reads the report from its inbox."""
    target = home / "self-audit"
    (target / "inbox").mkdir(parents=True)
    rid = _file(home, title="t", detail="d", target="self-audit", target_dir=target)
    [message] = (target / "inbox").glob("msg-rep-*.json")
    assert f"REPORT {rid} from routine `builder`" in message.read_text(encoding="utf-8")


def test_the_stream_carries_the_whole_disposal(home):
    """What a report answers and closes is on its hook, or the ledger could not be rebuilt
    from it."""
    first = _file(home, title="a defect", detail="d", target="self-audit")
    reply = _file(home, routine="self-audit", run_id="self-audit:1", title="fixed", detail="d",
                  target="builder",
                  disposal=Disposal(answers=first, closes=True))

    hook = next(h for h in hookstore.read_hooks(home) if h.id == reply)

    assert hook.payload["answers"] == first
    assert hook.payload["closes"] is True
    assert hook.addressee == "routine:builder"


def test_a_fold_is_two_rows_about_two_ids_on_one_stream(home):
    """`supersedes` folds a row into a carrier: the carrier names what it took over, and the
    folded id gets its own later row."""
    old = _file(home, title="routed once", detail="d")

    carrier = _file(home, title="taking it over", detail="d", target="self-audit",
                    supersedes=(old,))

    rows = [h for h in hookstore.read_hooks(home) if h.source == "report"]
    by_id = {}
    for h in rows:
        by_id.setdefault(h.id, []).append(h)
    assert by_id[carrier][0].payload["supersedes"] == [old]
    fold = by_id[old][-1]
    assert fold.payload == {"event": "superseded", "by": carrier, "to": "self-audit"}
    assert fold.disposition == "settled"


def test_a_delivery_and_a_retraction_are_facts_on_the_stream(home):
    """A delivery leaves the thread open, since the target owes an answer; a retraction
    settles it."""
    target_dir = home / "self-audit"
    (target_dir / "inbox").mkdir(parents=True)
    rid = _file(home, title="pick this up", detail="d", target="self-audit",
                target_dir=target_dir)

    ledger.stamp_delivered(home, [{"report": rid}], run_id="self-audit:2")
    events = [h for h in hookstore.read_hooks(home) if h.id == rid and h.payload.get("event")]

    assert [h.payload["event"] for h in events] == ["delivered"]
    assert events[0].payload["run_id"] == "self-audit:2"
    assert events[0].disposition == "open"

    second = _file(home, title="withdraw me", detail="d", target="self-audit",
                   target_dir=target_dir)
    ledger.retract_report(home, second)
    retracted = [h for h in hookstore.read_hooks(home)
                 if h.id == second and h.payload.get("event") == "retracted"]

    assert len(retracted) == 1
    assert retracted[0].disposition == "settled"


def test_the_ledger_rebuilds_from_the_hook_stream_alone(home):
    """Folding the stream gives the file row for row, so the file is a derived view."""
    target_dir = home / "self-audit"
    (target_dir / "inbox").mkdir(parents=True)
    one = _file(home, title="one", detail="d", target="self-audit", target_dir=target_dir)
    two = _file(home, title="two", detail="d")
    _file(home, routine="self-audit", run_id="self-audit:1", title="answering", detail="d",
          target="builder", disposal=Disposal(answers=one, closes=True))
    _file(home, title="folding", detail="d", target="self-audit", supersedes=(two,))
    ledger.stamp_delivered(home, [{"report": one}], run_id="self-audit:2")

    rebuilt = ledger.rebuild(home)
    read = ledger.read_reports(ledger.reports_path(home))

    assert rebuilt == read


def test_a_hook_write_failure_refuses_the_filing(home, monkeypatch):
    """A filing whose hook cannot be written leaves no ledger row either: one store ahead of
    the other is the failure a single writer exists to end."""
    def boom(*_a, **_k):
        raise OSError("the control directory is read-only")

    monkeypatch.setattr(hookstore, "write", boom)

    assert ledger.file_report(home, routine="builder", run_id="builder:1", title="t",
                               detail="d", target="self-audit") is None
    assert ledger.read_reports(ledger.reports_path(home)) == []
