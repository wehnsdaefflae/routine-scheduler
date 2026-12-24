"""A fold of the hook stream BY RECIPIENT, which the raw stream cannot answer (F945). The operator's ruling is one stream and one page — the hook stream subsuming Messages — and every such reading groups rows by whom they are about. But a report's LIFECYCLE rows (`delivered`, `retracted`, `superseded`) all carry `addressee: triage` whatever the report's recipient is, because the ledger projection must stay invertible and the ledger's event rows have no target field; the recipient of a lifecycle fact lives in the payload's `to`, or only on the FILING row for the same id. Under test is `hooks/hookwho`: that a filing is attributed to the routine it addressed, that a delivery is attributed to the report's recipient rather than to triage, that the round trip the projection depends on is untouched, and that the fold is not vacuous — it really does disagree with the naive reading on exactly the rows F945 measured. Step 5 widens the subject from report rows to EVERY source, because the page that reads the stream has to read all of it: a row whose addressee names no routine of its own (a reminder a run left itself, a run-tree hand-back) is attributed through its origin, and the fold groups every row rather than only the report ones. Nothing here writes a ledger or a stream: the hooks are built in memory through the real inverse and the functions under test are pure, so there is no fixture that could drift from production's source."""

from __future__ import annotations

import pytest

from rsched.hooks.model import Hook, addressee, split_addressee
from rsched.messages.reports.reportinv import hook_of_row
from rsched.messages.reports.reportproj import rows_for
from rsched.readmodels.hookwho import OPERATOR, TRIAGE, by_recipient, concerns, recipients

#: The ledger shapes F945's census found, as rows: two filings (one addressed, one triage) and
#: the lifecycle facts about them. Read back through the real inverse, so these are the hooks the
#: live stream actually holds rather than hand-built approximations.
ROWS = [
    {"id": "R1", "ts": "2026-07-19T21:20:06+02:00", "routine": "a", "run_id": "a:1",
     "title": "t", "detail": "d"},
    {"id": "R2", "ts": "2026-07-20T10:00:00+02:00", "routine": "a", "run_id": "a:2",
     "title": "t", "detail": "d", "target": "b"},
    {"id": "R2", "event": "delivered", "ts": "2026-07-23T10:00:00+02:00", "run_id": "b:1"},
    {"id": "R1", "event": "superseded", "ts": "2026-07-24T10:00:00+02:00", "by": "R4",
     "to": "b"},
]


def _stream() -> list[Hook]:
    return [hook_of_row(row) for row in ROWS]


def test_the_raw_addressee_attributes_every_lifecycle_row_to_triage():
    """The defect this fold exists for, stated as a measurement rather than as a claim: read
    off the addressee alone, a delivery of a report addressed to `b` lands under triage."""
    delivered = next(h for h in _stream() if (h.payload or {}).get("event") == "delivered")
    assert split_addressee(delivered.addressee) == (TRIAGE, "")


def test_a_filing_is_attributed_to_the_routine_it_addressed():
    filing = next(h for h in _stream()
                  if h.id == "R2" and not (h.payload or {}).get("event"))
    assert concerns(filing) == "b"


def test_a_filing_addressed_to_nobody_is_triage():
    filing = next(h for h in _stream()
                  if h.id == "R1" and not (h.payload or {}).get("event"))
    assert concerns(filing) == TRIAGE


def test_a_lifecycle_row_naming_its_recipient_is_attributed_to_it():
    """`superseded` carries `to`, so the fact answers for itself and needs no filing."""
    superseded = next(h for h in _stream() if (h.payload or {}).get("event") == "superseded")
    assert concerns(superseded) == "b"


def test_a_lifecycle_row_naming_nobody_is_attributed_through_its_filing():
    """The case that cannot be answered row-by-row: `delivered` carries no `to`, so the
    recipient comes from the FILING for the same id — which is why the fold takes the stream."""
    stream = _stream()
    delivered = next(h for h in stream if (h.payload or {}).get("event") == "delivered")
    assert concerns(delivered, recipients(stream)) == "b"
    # and without the filings map it falls back to triage rather than inventing an answer
    assert concerns(delivered) == TRIAGE


def test_the_fold_groups_every_report_row_by_whom_it_concerns():
    groups = by_recipient(_stream())
    assert sorted(groups) == sorted(["b", TRIAGE])
    assert [h.id for h in groups["b"]] == ["R2", "R2", "R1"], "the filing, its delivery, the fold"
    assert [h.id for h in groups[TRIAGE]] == ["R1"]


def test_the_fold_disagrees_with_the_naive_reading_on_the_rows_f945_measured():
    """Not vacuous: of the four rows, the two LIFECYCLE ones are exactly where the naive
    addressee fold and this one differ, and that is the whole finding."""
    stream = _stream()
    filings = recipients(stream)
    naive = [split_addressee(h.addressee)[1] or TRIAGE for h in stream]
    folded = [concerns(h, filings) for h in stream]
    assert naive == [TRIAGE, "b", TRIAGE, TRIAGE]
    assert folded == [TRIAGE, "b", "b", "b"]
    assert sum(n != f for n, f in zip(naive, folded, strict=True)) == 2


def test_a_row_that_is_not_a_report_is_read_off_its_addressee():
    """The stream carries injections, reminders and one-shots too; a fold over the whole file
    must not mis-read them, so a non-report answers from its addressee."""
    injection = Hook(id="x", source="injection", trigger={"kind": "send"},
                     addressee=addressee("routine", "c"), payload={}, delivery="next_prompt",
                     disposition="open", origin={}, ts="t")
    assert concerns(injection) == "c"
    assert [h.id for h in by_recipient([injection])["c"]] == ["x"], "and it IS folded"


def test_every_source_is_folded_and_not_only_the_report_rows():
    """The widening step 5 needed, stated as the count: the fold covers the stream, so no row
    is silently absent from a page whose whole claim is that it reads the stream."""
    rows = [*_stream(),
            Hook(id="i1", source="injection", addressee="run:c:20261122-090000",
                 origin={"routine": "c"}, ts="t"),
            Hook(id="rem1", source="reminder", addressee="self", origin={"routine": "c"},
                 ts="t")]

    groups = by_recipient(rows)

    assert sum(len(v) for v in groups.values()) == len(rows)
    assert [h.id for h in groups["c"]] == ["i1", "rem1"]


def test_an_injection_is_attributed_to_the_routine_its_run_belongs_to():
    """An injection is addressed to a live RUN (`run:<slug>:<stamp>`), and the thing a reader
    groups by is the routine — read off the id's own first segment, the inverse of how a run id
    is minted, so no second convention for parsing one exists."""
    injected = Hook(id="i1", source="injection", addressee="run:alpha:20261122-090000",
                    origin={"routine": "alpha"}, ts="t")

    assert concerns(injected) == "alpha"


def test_a_reminder_a_run_left_itself_is_attributed_through_its_origin():
    """`self` names no routine BY DESIGN — it is read from inside the run that wrote it — so the
    row's own provenance is where its subject is written down. Measured over the live stream,
    every reminder row carries `origin.routine`, and without this clause the whole reminder
    layer folds into triage."""
    own = Hook(id="rem-1", source="reminder", addressee="self",
               origin={"routine": "alpha", "run_id": "alpha:20261122-090000"}, ts="t")

    assert concerns(own) == "alpha"


def test_a_run_tree_hand_back_is_attributed_through_its_origin_too():
    """`parent` and `child:<label>` are relative addresses for the same reason, and a hand-back
    belongs to the routine whose tree produced it."""
    up = Hook(id="rt-1", source="runtree", addressee="parent",
              origin={"routine": "alpha"}, ts="t")
    down = Hook(id="rt-2", source="runtree", addressee=addressee("child", "D266"),
                origin={"routine": "alpha"}, ts="t")

    assert concerns(up) == "alpha" and concerns(down) == "alpha"


def test_a_row_for_the_operator_is_its_own_group_rather_than_a_routines():
    """Triage and the operator are the two groups that name work for a PERSON. Folding either
    into a routine's row would hide the only two queues a human has to drain."""
    for_him = Hook(id="D1", source="item", addressee="operator",
                   origin={"routine": "self-audit"}, ts="t")

    assert concerns(for_him) == OPERATOR
    assert OPERATOR != TRIAGE


def test_a_row_naming_nobody_at_all_is_triage_rather_than_lost():
    """A row with neither a named addressee nor an origin routine still has to land somewhere:
    triage is "I cannot name the owner", which is exactly this case."""
    bare = Hook(id="x", source="item", addressee="triage", origin={}, ts="t")

    assert concerns(bare) == TRIAGE


def test_a_one_shots_lifecycle_row_is_still_read_off_its_addressee():
    """The case the source check is actually FOR, and the one a weaker test missed: a one-shot
    ends with a later row carrying an `event` (`fired` · `cancelled` · `skipped`), exactly like
    a report's lifecycle fact. Read as a report it would be attributed through the report
    filings — i.e. to triage — instead of to the routine the one-shot was armed for."""
    fired = Hook(id="s1", source="schedule_once", trigger={"kind": "send", "event": "fired"},
                 addressee=addressee("routine", "d"), payload={"event": "fired"},
                 delivery="next_prompt", disposition="settled", origin={}, ts="t")
    assert concerns(fired, {"s1": "wrong"}) == "d"


@pytest.mark.parametrize("row", ROWS, ids=[f"{r['id']}-{r.get('event') or 'filing'}"
                                           for r in ROWS])
def test_the_projection_stays_invertible(row):
    """The invariant this step must not break: the reader adds a reading and changes no row, so
    `rows_for(hook_of_row(row)) == row` still holds for every shape the ledger has."""
    assert rows_for(hook_of_row(row)) == row
