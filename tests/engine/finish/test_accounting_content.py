"""What an `accounting` must hold to answer for the lines a finish owes. A field that never arrived,
an entry that is missing, one with nothing after its verdict and one holding only a placeholder are
four findings, each refused once in its own words, at the finish and at a job's checkpoint alike."""

from __future__ import annotations

import pytest
import yaml

from helpers import server_for, set_capabilities, transcript_events
from rsched.core.paths import read_json
from rsched.engine.finish import accounting, runrecord
from rsched.engine.loop.runtime import run_routine
from rsched.fleet import jobs
from scripted_endpoint import WORKFLOW_MD, finish

TS = "20261023-090000"

DONE = [{"id": "d1", "stage": "", "text": "a"}, {"id": "d2", "stage": "", "text": "b"},
        {"id": "d3", "stage": "", "text": "c"}]
OUTCOMES = [{"id": "g1", "judge": "run", "text": "x"}]
CLEAN = {"absent": [], "missing": [], "bare": [], "placeholder": [], "refused": []}

#: Every shape a run's test finish took, and the SHORTEST real entries the fleet carries: each of
#: those is a true account of a line that was not due, so none may ever be refused.
PLACEHOLDERS = ["d1 met: test", "d2 met: test", "d3 not due: test", "g1 distance: test"]
REAL_SHORT = ["d1 not due: no filing", "d2 not due: no letter due",
              "d3 not due: no letter to archive", "g1 distance: no letter was due (d5)"]

DONE_WHEN_MD = WORKFLOW_MD.rstrip() + """

## Done when

- d1 — the figures are checked against the ledger
- d2 — the digest is published and its link resolves
"""


@pytest.mark.parametrize("nothing", [None, [], "", "d1 met: x", ["   "], ["", " "], 0])
def test_a_field_with_no_entry_in_it_did_not_arrive(nothing):
    """Whatever shape a constrained decoder left it in. A string is not the field, and a list of
    blanks carries no entry."""
    assert not accounting.arrived(nothing), nothing


def test_one_entry_is_a_field_that_arrived_whatever_it_says():
    assert accounting.arrived(["d1 met: the ledger matches"])
    assert accounting.arrived(["nonsense that will not parse"])


@pytest.mark.parametrize(("entries", "found"), [
    pytest.param(None, {"absent": ["d1", "d2", "d3", "g1"]}, id="nothing-arrived"),
    pytest.param(["garbage"], {"missing": ["d1", "d2", "d3", "g1"]}, id="arrived-unreadable"),
    pytest.param(["d1 met: the ledger matches"], {"missing": ["d2", "d3", "g1"]},
                 id="arrived-short"),
    pytest.param(PLACEHOLDERS, {"placeholder": PLACEHOLDERS}, id="placeholders"),
    pytest.param(REAL_SHORT, {}, id="short-and-real"),
    pytest.param(["d1 met:", "d2 met: test", "d3 met: the ledger matches", "g1 met: it holds"],
                 {"bare": ["d1"], "placeholder": ["d2 met: test"]}, id="bare-is-not-a-placeholder"),
    pytest.param([*REAL_SHORT, "d9 met: test"], {}, id="a-line-the-finish-does-not-owe"),
])
def test_each_gap_is_one_finding(entries, found):
    """Entries come back verbatim, and never under two headings: one gap is refused once."""
    got = accounting.problems(accounting.parse(entries or []), DONE, OUTCOMES,
                              arrived=entries is not None)
    assert got == {**CLEAN, **found}


@pytest.mark.parametrize("clause", ["test", "TBD", "tbd.", "n/a", "N/A", "na", "none",
                                    "nothing", "todo", "placeholder", "-", "?", "...", "x",
                                    "xxx", "ok", "OK.", "done", "yes", "same", "ok, done",
                                    "  ", "—", "stub"])
def test_a_clause_of_only_placeholder_words_or_punctuation_is_a_placeholder(clause):
    assert accounting.is_placeholder(clause), clause


@pytest.mark.parametrize("clause", ["no filing", "no letter due", "no letter to archive",
                                    "no letter was due (d5)", "the page reads back",
                                    "62 messages swept", "3 of 5 feeds parsed",
                                    "hwm advanced 363 to 364", "state/a.txt written",
                                    "nothing new since r:4", "no bookings this week"])
def test_a_clause_that_says_something_is_an_account(clause):
    """No length floor: the shortest real ones are shorter than some placeholders."""
    assert not accounting.is_placeholder(clause), clause


def test_a_placeholder_is_still_counted_by_its_verdict():
    """The counts are a ruler over what was claimed, not a second gate."""
    assert runrecord.accounting_counts(["d1 met: test", "d2 unmet: test"]) == \
        {"owed": 2, "met": 1, "unmet": 1, "not_due": 0}


# ---- what the refusal says -------------------------------------------------------------------

def _refusal(entries: list[str] | None) -> tuple[str, str]:
    """The finish gate's message and the checkpoint's shorter clause, for one accounting."""
    found = accounting.problems(accounting.parse(entries or []), DONE, [],
                                arrived=entries is not None)
    return accounting.deferral(found), accounting.gaps(found)


def test_an_absent_field_is_not_called_incomplete():
    """A run told its content was incomplete resends the content; told that nothing arrived, and
    that a shorter summary leaves the field room, it can act."""
    message, gaps = _refusal(None)
    assert "no `accounting` field arrived" in message and "SHORTER summary" in message
    assert "is incomplete" not in message
    assert "d1, d2, d3" in message and "Carry one entry per line you owe" in message
    assert "nothing was received for d1, d2, d3" in gaps and "no entry for" not in gaps


def test_an_incomplete_field_names_each_gap_and_only_those():
    message, gaps = _refusal(["d1 met: test", "d2 met: the digest is published"])
    assert message.startswith("OBSERVATION (finish deferred): your `accounting` is incomplete")
    assert "arrived" not in message
    named = message.split(". Carry one entry")[0]
    assert "d1 met: test" in named and "no entry for d3" in named and "d2" not in named
    assert "placeholder" in message and "observation or artefact" in message
    assert "d1 met: test" in gaps and "no entry for d3" in gaps
    assert "nothing after the verdict for d1" in _refusal(["d1 met:"])[1]


# ---- where it is asked -----------------------------------------------------------------------

@pytest.mark.parametrize(("sent", "category", "named"), [
    (None, "absent", ["d1", "d2"]),
    (["d1 met: test", "d2 not due: test"], "placeholder", ["d1 met: test", "d2 not due: test"]),
], ids=["absent", "placeholder"])
def test_a_finish_that_does_not_account_is_set_aside_once(make_routine, scripted, sent,
                                                          category, named):
    d = make_routine(slug="floorr", workflow_md=DONE_WHEN_MD)
    good = ["d1 unmet: the ledger is a day behind", "d2 not due: no digest was due this week"]
    scripted([{"say": "Reading the recipe.", "kind": "read_file", "path": "main.md"},
              {**finish(), "accounting": sent}, {**finish(), "accounting": good}])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    [deferred] = [e["payload"] for e in transcript_events(run_dir) if e["type"] == "observation"
                  and e["payload"].get("accounting")]
    assert {k: v for k, v in deferred["accounting"].items() if v} == {category: named}
    assert all(name in deferred["message"] for name in named)
    assert read_json(run_dir / "status.json")["accounting"] == good


@pytest.mark.parametrize(("sent", "reason"), [
    (None, "nothing was received for d1"), (["d1 met: test"], "d1 met: test")],
    ids=["absent", "placeholder"])
def test_a_job_checkpoint_is_held_to_the_same_content(make_routine, scripted, sent, reason):
    """It answers for the JOB recipe's own Done when."""
    d = make_routine(slug="floorj")
    set_capabilities(d, actions=[], utils=[], runs="last", jobs="on")
    raw = yaml.safe_load((d / "routine.yaml").read_text())
    (d / "routine.yaml").write_text(yaml.safe_dump(raw | {"permissions": []}))
    jobs.save(d, {"version": 1, "deleted": [], "run": {}, "jobs": [
        {"id": "alpha", "title": "Alpha", "brief": "steward alpha", "state": "active"}]})
    (d / "jobs" / "alpha").mkdir(parents=True, exist_ok=True)
    (d / "jobs" / "alpha" / "main.md").write_text(
        "# Alpha\n\n## Done when\n\n- d1 — the alpha page is current\n")
    checkpoint = {"say": "Checkpoint.", "kind": "job", "verb": "checkpoint", "id": "alpha",
                  "outcome": "advanced", "summary": "x"}
    good = ["d1 met: republished rev 4"]
    scripted([{"say": "Open it.", "kind": "job", "verb": "open", "id": "alpha"},
              {**checkpoint, "accounting": sent}, {**checkpoint, "accounting": good},
              finish(summary="alpha processed")])
    status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    assert status == "ok"
    refused = [e["payload"] for e in transcript_events(run_dir) if e["type"] == "observation"
               and e["payload"].get("rejected") and reason in e["payload"].get("reason", "")]
    assert len(refused) == 1
    assert jobs.find(jobs.load(d), "alpha")["last"]["accounting"] == good
