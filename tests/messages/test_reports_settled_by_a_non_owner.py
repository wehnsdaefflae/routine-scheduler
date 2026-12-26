"""`rsched reports --wrongly-settled`: the rows somebody other than their owner disposed of, so the
owner never read them."""

from __future__ import annotations

import json

import pytest

from rsched.cli import main
from rsched.messages.reports.disposal import Disposal
from rsched.messages.reports.ledger import (
    file_report,
    read_reports,
    reports_path,
    retract_report,
)
from rsched.messages.reports.threads import disposed_by_non_owner

FINDER, TRIAGE, MENDER = "freelance-radar", "self-audit", "global-utils-review"


def _file(home, sender: str, target: str = "", title: str = "t", **disposal) -> None:
    assert file_report(home, routine=sender, run_id=f"{sender}:20260915-120000", title=title,
                       target=target, disposal=Disposal(**disposal)) is not None


def _listed(home) -> list[dict]:
    return disposed_by_non_owner(read_reports(reports_path(home)))


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".control").mkdir()
    return tmp_path


def test_a_sender_that_retired_its_own_unread_row_is_listed(home):
    """The row left triage without having been read, so it has no owner to name."""
    _file(home, FINDER, title="web-request clobbers --out")
    _file(home, FINDER, answers="R1")
    (found,) = _listed(home)
    filed = read_reports(reports_path(home))[0]
    assert found == {"id": "R1", "sender": FINDER, "title": filed["title"], "ts": filed["ts"],
                     "owner": "", "disposed_by": "R2", "disposer": FINDER}


def test_a_third_routine_that_settled_a_row_is_listed_with_its_owner(home):
    _file(home, TRIAGE, MENDER)
    _file(home, FINDER, TRIAGE, settles=("R1",))
    (found,) = _listed(home)
    assert (found["id"], found["owner"], found["disposer"], found["disposed_by"]) == (
        "R1", MENDER, FINDER, "R2")


@pytest.mark.parametrize(("sender", "target", "owner"), [
    (TRIAGE, MENDER, MENDER), (TRIAGE, "", TRIAGE)], ids=["its reader", "triage"])
def test_a_row_its_owner_settled_is_not_listed_whoever_names_it_later(home, sender, target, owner):
    """The first disposal decides, or every thread still talked about would join the list."""
    _file(home, sender, target)
    _file(home, owner, answers="R1", closes=True)
    assert _listed(home) == []
    _file(home, FINDER, settles=("R1",))
    assert _listed(home) == []


def test_a_retracted_reply_and_an_unknown_id_took_no_row_out(home):
    """The one never arrived, and the other names nothing that could be lost."""
    _file(home, TRIAGE, MENDER)
    _file(home, FINDER, TRIAGE, settles=("R1", "R99"))
    retract_report(home, "R2")
    _file(home, FINDER, settles=("R99",))
    assert _listed(home) == []


def test_the_command_lists_them_for_a_person_and_as_json(cli_server, capsys):
    home = cli_server.routines_home
    _file(home, FINDER, title="web-request clobbers --out")
    _file(home, FINDER, answers="R1")
    assert main(["reports", "--wrongly-settled"]) == 0
    said = capsys.readouterr()
    assert all(part in said.out for part in ("R1", FINDER, "web-request clobbers --out"))
    assert "non-owner disposals: 1" in said.err
    assert main(["reports", "--wrongly-settled", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"wrongly_settled": _listed(home), "count": 1}


def test_an_instance_with_no_ledger_yet_has_lost_nothing(cli_server, capsys):
    assert main(["reports", "--wrongly-settled", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"wrongly_settled": [], "count": 0}
