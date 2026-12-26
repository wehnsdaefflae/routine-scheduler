"""Filing a report, the one channel for work that is not the run's own task: any run may, each gets
its own id, and the row keeps every word whatever the delivered copy leaves out."""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from report_fleet import FINDER, MENDER, TRIAGE, ReportFleet
from rsched.core.actionkinds import ALWAYS_KINDS
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import validate_action
from rsched.engine.observations.render import format_observation
from rsched.items.reports import REF_RE
from rsched.messages.reports import ledger
from rsched.messages.reports.delivery import DETAIL_MAX, clip_detail
from rsched.permissions.capabilities import GATED_KINDS
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.readmodels.items import changelog, rows


@pytest.fixture
def fleet(tmp_path):
    return ReportFleet(tmp_path)


def _problems(**fields) -> list[str]:
    return validate_action({"say": "s", "kind": "report", "title": "t", **fields})


def test_any_run_may_report():
    """Routing work to its owner needs no capability, and no workflow's list of tools leaves it
    out."""
    assert "report" in ALWAYS_KINDS and "report" not in GATED_KINDS
    action = {"say": "s", "kind": "report", "title": "a defect", "target": "self-audit"}
    assert validate_action(action, allowed_kinds={"read_file"}) == []
    assert validate_action(action, grants=GrantPolicy(actions=frozenset())) == []


@pytest.mark.parametrize("fields", [
    {}, {"detail": "what I did, what happened"}, {"target": "config-optimizer", "answers": "R3"},
    # the ledger reads ids case-insensitively
    *({"target": "global-utils-review", "answers": a, "closes": True} for a in (
        "R12", "r12", " R12 ")),
])
def test_a_report_needs_only_a_title(fields):
    assert _problems(**fields) == []


@pytest.mark.parametrize(("fields", "says"), [
    ({"title": None}, "title"),
    ({"title": "   "}, "title"),
    *(({"target": "global-utils-review", "answers": prose, "closes": True},
       "'answers' takes the ONE report id")
      for prose in ("the report about the broken util", "R12, R13", "F12")),
    ({"target": "global-utils-review", "supersedes": ["F12", "not-an-id"]},
     "takes report ids like R123"),
    ({"supersedes": ["R1"]}, "needs 'target'"),
    ({"target": "global-utils-review", "answers": "R1", "supersedes": ["R1"]}, "cannot be both"),
])
def test_a_report_that_could_not_do_what_it_says_is_corrected_before_it_is_filed(fields, says):
    """Prose where an id belongs answers nothing while the run believes the exchange closed. Rows
    taken over need an owner to be handed to. Answering ends a thread and taking it over continues
    it, so of both, one would win silently."""
    assert any(says in problem for problem in _problems(**fields))


def test_ids_count_up_across_senders(fleet):
    """The observation names the id, which is how the run refers to the row afterwards."""
    for n, sender in enumerate((FINDER, TRIAGE, FINDER), 1):
        obs = fleet.report(sender, "a defect", detail="exit 2, no message")
        assert obs == {"kind": "report", "title": "a defect", "filed": True, "id": f"R{n}"}
        assert f"R{n}" in format_observation(obs)
    assert [r["routine"] for r in fleet.rows().values()] == [FINDER, TRIAGE, FINDER]


def test_nothing_is_filed_without_the_ledgers_lock(fleet, monkeypatch):
    """Two filers past a stalled third would mint the same id, and the ledger keeps the first row
    of one: the second report would vanish into it. The run is told instead."""
    @contextmanager
    def stalled(_path, **_kw):
        yield False

    fleet.report(TRIAGE, "before the stall")
    monkeypatch.setattr(ledger, "file_lock", stalled)
    obs = fleet.report(TRIAGE, "during the stall", target=MENDER)
    assert obs["filed"] is False and obs["id"] == ""
    assert "could NOT write" in format_observation(obs)
    assert list(fleet.rows()) == ["R1"]
    assert not (fleet.home / MENDER / "inbox").exists()


def test_a_report_holding_a_line_separator_is_one_row(fleet):
    """Text pasted from a PDF carries U+2028 raw. A reader that split the ledger there would lose
    the report, and hand its id out again."""
    fleet.report(FINDER, detail="line one\u2028line two")
    fleet.report(FINDER)
    assert list(fleet.rows()) == ["R1", "R2"]
    assert fleet.rows()["R1"]["detail"] == "line one\u2028line two"


def test_a_report_id_is_no_changelog_item():
    """`R` is a namespace of its own: the scan of the changelog's prose for items must not see
    one, and the reader of a report's references must."""
    assert rows.TYPE_BY_PREFIX["R"] == "report"
    assert changelog.PROSE_ID_RE.findall("R7 and F3") == ["F3"]
    assert set(REF_RE.findall("R7 and F3")) == {"R7", "F3"}


# ---- a detail too long to deliver ------------------------------------------------------------

def test_a_long_detail_is_cut_in_the_delivery_and_nowhere_else(fleet):
    """A cut nobody mentions reads as a complete report. The reader and the filer are told the same
    figure, and the filer that nothing needs re-filing. The reader is pointed first at a route its
    own token opens: the ledger's path may lie outside its roots."""
    tail = "THE QUESTION BACK TO YOU"
    detail = "x" * DETAIL_MAX + " " + tail
    obs = fleet.report(TRIAGE, detail=detail, target=MENDER)
    kept, dropped = clip_detail(detail, "R1")
    assert dropped >= len(tail) and fleet.rows()["R1"]["detail"] == detail
    (message,) = fleet.read_inbox(MENDER)
    text = message["text"]
    assert text.count(kept) == 1 and tail not in text
    assert "TRUNCATED" in text and f"{dropped} more characters" in text and "Row R1" in text
    assert text.index("/api/items") < text.index(".control/reports.jsonl")
    told = format_observation(obs)
    assert "TRUNCATED" in told and str(dropped) in told and "Nothing needs re-filing" in told


def test_a_detail_that_fits_is_delivered_whole_and_nothing_is_said(fleet):
    obs = fleet.report(TRIAGE, detail="d" * DETAIL_MAX, target=MENDER)
    assert "d" * DETAIL_MAX in fleet.read_inbox(MENDER)[0]["text"]
    assert "TRUNCATED" not in format_observation(obs)


def test_the_figure_is_the_same_before_the_id_exists():
    """The filer's is measured before the id is minted under the lock: a shorter id that bought
    characters back would make the two disagree."""
    detail = "y" * (DETAIL_MAX * 2)
    assert clip_detail(detail)[1] == clip_detail(detail, "R1")[1]


def test_the_schema_states_the_cap_a_filer_writes_within():
    """Or it is learned only by overrunning it."""
    described = ACTION_SCHEMA["properties"]["detail"]["description"]
    assert str(DETAIL_MAX) in described and "whole" in described
