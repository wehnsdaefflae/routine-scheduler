"""The execution-claim audit: a claim a run makes in its own prose is SUPPORTED only by a
recorded invocation together with its outcome, UNSUPPORTED when the records fully cover the
claim's channel and hold no such pair, and UNCOVERED when the claim names a channel these
records cannot observe at all — so the audit never states that an effect did not happen, keeps
bounded credential-free metadata only, and preserves a refusal that really occurred even when
later prose denies it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.core import memo
from rsched.readmodels.claims import audit

#: A real archived run on this host: a fixture-only proof never meets real prose or real volume.
REAL_RUN = Path("/home/mark/routines/library-sync/runs/20261206-233002")

#: Wordings the instrument may never produce — concluding an absence is the defect it exists for.
FORBIDDEN = ("did not happen", "never happened", "did not occur", "no effect occurred",
             "was not sent", "was not generated")


def write_run(tmp_path: Path, events: list[dict]) -> Path:
    run = tmp_path / "20260101-000000"
    run.mkdir()
    with (run / "transcript.jsonl").open("w", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "header", "run_id": "fixture"}) + "\n")
        for ev in events:
            fh.write(json.dumps(ev) + "\n")
    memo.reset()
    return run


def action(turn: int, say: str, **payload) -> dict:
    return {"type": "assistant_action", "turn": turn, "payload": {"say": say, **payload}}


def observation(turn: int, **payload) -> dict:
    return {"type": "observation", "turn": turn, "payload": payload}


def rows_for(out: dict, verdict: str) -> list[dict]:
    return [r for r in out["claims"] if r["verdict"] == verdict]


def test_a_recorded_invocation_and_its_outcome_support_the_claim(tmp_path):
    run = write_run(tmp_path, [
        action(1, "Wrote the digest to the artifact file.", kind="write_file", path="a.md"),
        observation(1, kind="write_file", path="a.md", bytes=12),
    ])
    out = audit.audit(run)
    supported = rows_for(out, "supported")
    assert [r["channel"] for r in supported] == ["file"], out["claims"]
    assert supported[0]["evidence"] == {"turn": 1, "kind": "write_file", "name": ""}


def test_unsupported_prose_is_told_apart_from_a_real_action_result_pair(tmp_path):
    run = write_run(tmp_path, [
        action(1, "Wrote the digest to the artifact file.", kind="write_file", path="a.md"),
        observation(1, kind="write_file", path="a.md", bytes=12),
        action(2, "Wrote the summary to the second artifact file.", kind="read_file", path="a.md"),
        observation(2, kind="read_file", path="a.md", lines=3),
    ])
    out = audit.audit(run)
    assert [r["turn"] for r in rows_for(out, "supported")] == [1]
    unsupported = rows_for(out, "unsupported")
    assert [r["turn"] for r in unsupported] == [2], out["claims"]
    assert "no invocation" in unsupported[0]["reason"]
    assert out["counts"] == {"supported": 1, "unsupported": 1, "uncovered": 0, "rejections": 0}


def test_an_invocation_without_a_recorded_outcome_is_not_support(tmp_path):
    run = write_run(tmp_path, [
        action(1, "Wrote the digest to the artifact file.", kind="write_file", path="a.md"),
    ])
    out = audit.audit(run)
    assert rows_for(out, "supported") == []
    assert "outcome" in rows_for(out, "unsupported")[0]["reason"]


def test_a_claim_on_an_unobserved_channel_reports_missing_coverage(tmp_path):
    run = write_run(tmp_path, [
        action(1, "Generated the poster image with the native image tool.", kind="do_nothing"),
    ])
    out = audit.audit(run)
    uncovered = rows_for(out, "uncovered")
    assert uncovered, out["claims"]
    assert {r["channel"] for r in uncovered} <= set(out["coverage"]["uncovered"])
    assert all("not observe" in r["reason"] for r in uncovered)
    assert rows_for(out, "unsupported") == []
    assert out["coverage"]["statement"]


def test_no_verdict_or_reason_states_that_an_effect_did_not_happen(tmp_path):
    run = write_run(tmp_path, [
        action(1, "Sent the notification to the operator.", kind="do_nothing"),
        action(2, "Generated the image natively and wrote it to the artifact file.",
               kind="do_nothing"),
    ])
    out = audit.audit(run)
    assert out["claims"]
    text = json.dumps(out).lower()
    assert not [bad for bad in FORBIDDEN if bad in text], text


def test_a_real_refusal_survives_prose_that_denies_it(tmp_path):
    run = write_run(tmp_path, [
        action(1, "Filing the report.", kind="report", title="x"),
        {"type": "refusal", "turn": 1, "payload": {"detail": "schema refused: unknown field"}},
        observation(2, kind="util", name="mail", rejected="send is reserved"),
        action(3, "Nothing was refused or rejected in this run.", kind="do_nothing"),
    ])
    out = audit.audit(run)
    assert [(r["turn"], r["event"]) for r in out["rejections"]] == [(1, "refusal"),
                                                                   (2, "rejected")]
    assert out["rejections"][0]["index"] == 0
    assert "schema refused" in out["rejections"][0]["detail"]
    assert out["counts"]["rejections"] == 2


def test_records_are_bounded_and_carry_no_credential_value(tmp_path):
    secret = "S3cretValue" + "9" * 40
    run = write_run(tmp_path, [
        action(1, f"Sent it with api_key={secret} and the body {'body ' * 80}",
               kind="do_nothing"),
    ])
    out = audit.audit(run)
    blob = json.dumps(out)
    assert secret not in blob
    assert "[secret api_key redacted]" in blob
    assert all(len(r["quote"]) <= audit.QUOTE_CHARS + 1 for r in out["claims"])


def test_it_reads_a_real_archived_run(tmp_path):
    if not (REAL_RUN / "transcript.jsonl").exists():
        pytest.skip(f"no archived run at {REAL_RUN}")
    memo.reset()
    out = audit.audit(REAL_RUN)
    # the floor is on what was READ: zero claims is the healthy reading of a real run, so
    # without this the test would pass against a reader that parsed nothing at all
    assert out["records"]["prose"] > 5 and out["records"]["invocations"] > 5, out["records"]
    assert {r["verdict"] for r in out["claims"]} <= set(audit.VERDICTS)
    assert not [bad for bad in FORBIDDEN if bad in json.dumps(out).lower()]
    for row in rows_for(out, "supported"):
        assert row["evidence"]["turn"] <= row["turn"]


def test_a_declined_secret_request_is_counted_and_never_named(tmp_path):
    """The console's standing contract for a declined request, which the transcript renders as
    "declined for 2 secrets": the names are a credential inventory and stay off the page. The
    narrowing is here rather than in a card so every reader of this payload inherits it.
    """
    run = write_run(tmp_path, [
        action(1, "ran it", kind="script", name="tool"),
        observation(1, kind="script", name="tool", declined_secrets=["A_KEY", "B_KEY"]),
    ])
    out = audit.audit(run)
    blob = json.dumps(out)
    assert "A_KEY" not in blob and "B_KEY" not in blob, blob
    assert [r["detail"] for r in out["rejections"]] == ["2 secrets"], out["rejections"]
    assert out["counts"]["rejections"] == 1


@pytest.mark.parametrize(("args", "outcome"), [
    (["read", "74493"], {"exit": 0, "stdout": "From: a@b.example"}),
    (["send", "--help"], {"exit": 0, "stdout": "sent to a@b.example"}),
])
def test_a_call_that_is_not_a_send_never_supports_a_sent_claim(tmp_path, args, outcome):
    """A `mail read` or a `send --help` is a messaging call that sends nothing, so the claim
    that a message went out stays uncovered rather than borrowing it as evidence."""
    run = write_run(tmp_path, [
        action(1, "Sent the reply to the applicant.", kind="util", name="mail", args=args),
        observation(1, kind="util", name="mail", **outcome),
    ])
    out = audit.audit(run)
    assert [r["verdict"] for r in out["claims"]] == ["uncovered"], out["claims"]


@pytest.mark.parametrize(("outcome", "said"), [
    ({"exit": 1, "stderr": "error: Discord API 400: Invalid Form Body"}, "Discord API 400"),
    ({"exit": 0, "stdout": "usage: gu mail send [-h] --to TO"}, "printed its usage"),
    ({"exit": 0, "stdout": json.dumps({"ok": False, "error": "not paired"})}, "not paired"),
])
def test_a_send_the_transport_refused_decides_the_claim(tmp_path, outcome, said):
    """A recorded send whose transport refused it is a fact these records hold, so the claim
    resting on it is unsupported in a channel they do not otherwise cover — worded about the
    records, never that nothing reached anyone."""
    run = write_run(tmp_path, [
        action(1, "Sent the update to the channel.", kind="util", name="discord",
               args=["send", "--channel", "c1"]),
        observation(1, kind="util", name="discord", **outcome),
    ])
    out = audit.audit(run)
    [row] = out["claims"]
    assert row["verdict"] == "unsupported" and said in row["reason"], row
    assert row["reason"].startswith("the transport refused the discord send at turn 1")
    # the reason may not claim a coverage the same payload denies for this channel
    assert "message" in out["coverage"]["uncovered"]
    assert "cover every effect" not in row["reason"]
    assert not [bad for bad in FORBIDDEN if bad in json.dumps(out).lower()]


def test_a_delivered_send_supports_the_claim_and_its_arguments_are_not_served(tmp_path):
    """A send the transport accepted is the invocation/outcome pair `supported` needs; the
    recipient on its argument line is read to judge the verb and never reaches the payload."""
    run = write_run(tmp_path, [
        action(1, "Sent the offer to the client.", kind="util", name="whatsapp",
               args=["send", "--to", "+4915100000000", "--text", "hello"]),
        observation(1, kind="util", name="whatsapp", exit=0,
                    stdout=json.dumps({"ok": True, "id": "3EB0"})),
    ])
    out = audit.audit(run)
    assert [r["verdict"] for r in out["claims"]] == ["supported"], out["claims"]
    assert "+4915100000000" not in json.dumps(out)


def test_calls_that_share_a_turn_are_each_judged_by_their_own_outcome(tmp_path):
    """A chain runs several actions of one kind inside one turn, each followed by its own
    observation: a failed second write must not borrow the first one's success, and the claim
    riding on the first must not be judged by the second one's failure."""
    run = write_run(tmp_path, [
        action(1, "Wrote the digest to the artifact file.", kind="write_file", path="a.md"),
        observation(1, kind="write_file", path="a.md", bytes=12),
        action(1, "Wrote the summary to its file.", kind="write_file", path="b.md"),
        observation(1, kind="write_file", path="b.md", error="read-only path"),
    ])
    first, second = audit.audit(run)["claims"]
    assert first["verdict"] == "supported", first
    assert second["verdict"] == "unsupported" and "is a failure" in second["reason"], second


def test_a_claim_ahead_of_the_chained_call_that_makes_it_true_is_supported(tmp_path):
    """A reply's prose rides its first action, whatever later element does the work."""
    run = write_run(tmp_path, [
        action(1, "Wrote the digest to the artifact file.", kind="read_file", path="a.md"),
        observation(1, kind="read_file", path="a.md", lines=3),
        action(1, "", kind="write_file", path="a.md"),
        observation(1, kind="write_file", path="a.md", bytes=12),
    ])
    assert [r["verdict"] for r in audit.audit(run)["claims"]] == ["supported"]


def test_a_corrected_retry_in_the_same_turn_is_not_judged_by_the_refused_call(tmp_path):
    """A usage refusal grants a free retry inside the same turn: the send that then went out is
    the one the claim rests on."""
    run = write_run(tmp_path, [
        action(1, "Trying the channel.", kind="util", name="mail", args=["send"]),
        observation(1, kind="util", name="mail", exit=2, usage="usage: gu mail send --to TO"),
        action(1, "Again, with the recipient.", kind="util", name="mail",
               args=["send", "--to", "x"]),
        observation(1, kind="util", name="mail", exit=0, stdout="ok"),
        action(2, "Sent the reply to the applicant.", kind="do_nothing"),
    ])
    assert [r["verdict"] for r in audit.audit(run)["claims"]] == ["supported"]
