"""The run's execution-claim audit, served: `GET /api/runs/{id}/claims` carries the read model's
payload unchanged — each claim with its verdict, quote, reason and the recorded call that
evidences a supported one, the rejection chronology, the coverage limits and how much was read —
so the run page's panel renders verdicts rather than deriving them, and the route never states
that an effect did not happen.
"""

from __future__ import annotations

import pytest

from rsched.readmodels import memo
from run_builders import mk_run
from servers import authed_client, make_test_server

#: Wordings the served payload may never carry — concluding an absence is the defect the audit
#: exists to avoid, and a surface that reads this route would inherit it.
FORBIDDEN = ("did not happen", "never happened", "did not occur", "was not sent")

#: One claim of EACH verdict from one transcript: a file claim with its recorded pair
#: (supported), a second file claim with no pair of its own (unsupported — these records cover
#: the file channel in full), and an image claim on a channel they do not observe (uncovered).
EVENTS = [
    {"type": "header", "run_id": "clm:20260101-000000"},
    {"type": "assistant_action", "turn": 1,
     "payload": {"say": "Wrote the digest to the artifact file.", "kind": "write_file",
                 "path": "artifacts/digest.md"}},
    {"type": "observation", "turn": 1,
     "payload": {"kind": "write_file", "path": "artifacts/digest.md", "bytes": 12}},
    {"type": "assistant_action", "turn": 2,
     "payload": {"say": "Wrote the second artifact too.", "kind": "read_file",
                 "path": "artifacts/digest.md"}},
    {"type": "observation", "turn": 2,
     "payload": {"kind": "read_file", "path": "artifacts/digest.md", "lines": 3}},
    {"type": "assistant_action", "turn": 3,
     "payload": {"say": "Generated the poster image for the digest.", "kind": "do_nothing"}},
    {"type": "observation", "turn": 3, "payload": {"kind": "do_nothing", "rejected": "no"}},
]


@pytest.fixture
def claims_client(tmp_path, make_routine):
    make_routine(slug="clm")
    memo.reset()
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


def _rows(payload: dict, verdict: str) -> list[dict]:
    return [r for r in payload["claims"] if r["verdict"] == verdict]


def test_the_route_serves_one_verdict_per_claim_with_its_evidence(claims_client):
    c, tmp = claims_client
    mk_run(tmp / "routines" / "clm", "20260101-000000", "finished", transcript=EVENTS)

    out = c.get("/api/runs/clm:20260101-000000/claims")
    assert out.status_code == 200
    payload = out.json()
    assert payload["run"] == "20260101-000000"
    assert [r["turn"] for r in _rows(payload, "supported")] == [1]
    assert _rows(payload, "supported")[0]["evidence"] == {
        "turn": 1, "kind": "write_file", "name": ""}
    assert [r["turn"] for r in _rows(payload, "unsupported")] == [2]
    assert [r["channel"] for r in _rows(payload, "uncovered")] == ["image"]
    assert payload["counts"]["supported"] == 1
    assert payload["counts"]["unsupported"] == 1
    assert payload["counts"]["uncovered"] == 1
    assert all(r["quote"] for r in payload["claims"])
    assert all(r["reason"] for r in payload["claims"])


def test_the_payload_carries_the_coverage_limit_and_how_much_was_read(claims_client):
    """`records` is what tells "nothing was claimed" apart from "nothing was read", and
    `coverage.statement` is the limit in the audit's own words — the panel renders both, so the
    route has to carry both."""
    c, tmp = claims_client
    mk_run(tmp / "routines" / "clm", "20260101-010000", "finished", transcript=EVENTS)

    payload = c.get("/api/runs/clm:20260101-010000/claims").json()
    assert payload["records"] == {"prose": 3, "invocations": 3}
    assert "file" in payload["coverage"]["covered"]
    assert "image" in payload["coverage"]["uncovered"]
    assert payload["coverage"]["statement"]
    assert payload["coverage"]["scope"]
    blob = str(payload).lower()
    assert not [bad for bad in FORBIDDEN if bad in blob], payload["claims"]


def test_a_run_whose_transcript_holds_nothing_is_served_as_nothing_read(claims_client):
    """The majority case the panel must not render as a broken box: a header-only transcript
    yields no claims AND zero records, which is the signal the card uses to stay absent."""
    c, tmp = claims_client
    mk_run(tmp / "routines" / "clm", "20260101-020000", "finished",
           transcript=[{"type": "header", "run_id": "clm:20260101-020000"}])

    payload = c.get("/api/runs/clm:20260101-020000/claims").json()
    assert payload["claims"] == []
    assert payload["records"] == {"prose": 0, "invocations": 0}
    assert payload["counts"] == {"supported": 0, "unsupported": 0, "uncovered": 0,
                                 "rejections": 0}


def test_prose_cannot_remove_a_refusal_the_records_hold(claims_client):
    """The rejection chronology comes from the records alone, in their order and with their
    index — later prose withdrawing the claim leaves the row exactly where it was."""
    c, tmp = claims_client
    mk_run(tmp / "routines" / "clm", "20260101-030000", "finished", transcript=[
        {"type": "header", "run_id": "clm:20260101-030000"},
        {"type": "assistant_action", "turn": 1,
         "payload": {"say": "Sent the note.", "kind": "util", "name": "mail"}},
        {"type": "observation", "turn": 1,
         "payload": {"kind": "util", "name": "mail", "rejected": "send is reserved"}},
        {"type": "assistant_action", "turn": 2,
         "payload": {"say": "Nothing was refused in this run.", "kind": "do_nothing"}},
    ])

    payload = c.get("/api/runs/clm:20260101-030000/claims").json()
    assert [r["index"] for r in payload["rejections"]] == [0]
    assert payload["rejections"][0]["turn"] == 1
    assert "reserved" in payload["rejections"][0]["detail"]
    assert payload["counts"]["rejections"] == 1


def test_an_unknown_or_malformed_run_is_refused_like_every_other_run_read(claims_client):
    c, _tmp = claims_client
    assert c.get("/api/runs/clm:20990101-000000/claims").status_code == 404
    assert c.get("/api/runs/garbage/claims").status_code == 400
