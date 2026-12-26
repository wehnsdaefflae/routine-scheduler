"""What a run says it did, judged against its own records: supported by a recorded call and its
outcome, unsupported when records that cover the channel hold no such pair, uncovered otherwise.
The audit never says an effect did not happen, and keeps no credential."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.core import memo
from rsched.readmodels.claims import audit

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


def verdicts(run: Path) -> list[str]:
    return [row["verdict"] for row in audit.audit(run)["claims"]]


def test_a_recorded_invocation_and_its_outcome_support_the_claim(tmp_path):
    """The evidence names the turn and the call."""
    run = write_run(tmp_path, [
        action(1, "Wrote the digest to the artifact file.", kind="write_file", path="a.md"),
        observation(1, kind="write_file", path="a.md", bytes=12),
    ])
    out = audit.audit(run)
    supported = rows_for(out, "supported")
    assert [r["channel"] for r in supported] == ["file"], out["claims"]
    assert supported[0]["evidence"] == {"turn": 1, "kind": "write_file", "name": ""}


def test_a_claim_with_no_call_behind_it_is_unsupported(tmp_path):
    """A read is no write: one run, one claim of each kind."""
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
    """The run may have died on it."""
    run = write_run(tmp_path, [
        action(1, "Wrote the digest to the artifact file.", kind="write_file", path="a.md"),
    ])
    out = audit.audit(run)
    assert rows_for(out, "supported") == []
    assert "outcome" in rows_for(out, "unsupported")[0]["reason"]


def test_a_claim_in_a_channel_the_records_do_not_cover_is_uncovered(tmp_path):
    """The effect can also be taken outside these records, so nothing is concluded either way."""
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


def test_no_verdict_says_that_an_effect_did_not_happen(tmp_path):
    """A missing record is evidence about the records, never about the world."""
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
    """Both kinds of it, by the engine and by the host."""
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


def test_a_quote_is_bounded_and_carries_no_credential(tmp_path):
    """Enough to read the claim by, and the value of a named secret is masked in it."""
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


def test_a_whole_run_is_read_at_every_level_of_its_prose(tmp_path):
    """Ordinary narration claims nothing: what is counted is what was read, so an empty list of claims
    is an answer and not a reader that parsed nothing. A claim rests on a call at or before it."""
    events = []
    for turn in range(1, 30):
        kind = "write_file" if turn % 5 == 0 else "read_file"
        say = ("Wrote the section to the artifact file." if turn % 5 == 0
               else "The next source looks thin; reading on before deciding.")
        events += [action(turn, say, kind=kind, path=f"{turn}.md", note="state: half way"),
                   observation(turn, kind=kind, path=f"{turn}.md", lines=3)]
    out = audit.audit(write_run(tmp_path, events))
    assert (out["records"]["prose"], out["records"]["invocations"]) == (58, 29)
    assert [r["turn"] for r in rows_for(out, "supported")] == [5, 10, 15, 20, 25]
    assert len(out["claims"]) == 5
    assert all(r["evidence"]["turn"] <= r["turn"] for r in out["claims"])


def test_a_declined_secret_request_is_counted_and_never_named(tmp_path):
    """The names are an inventory of credentials, so they are dropped here and every reader of the
    payload inherits it."""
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
    """Reading mail, or asking for a command's help, sends nothing."""
    run = write_run(tmp_path, [
        action(1, "Sent the reply to the applicant.", kind="util", name="mail", args=args),
        observation(1, kind="util", name="mail", **outcome),
    ])
    assert verdicts(run) == ["uncovered"]


@pytest.mark.parametrize(("outcome", "said"), [
    ({"exit": 1, "stderr": "error: Discord API 400: Invalid Form Body"}, "Discord API 400"),
    ({"exit": 0, "stdout": "usage: gu mail send [-h] --to TO"}, "printed its usage"),
    ({"exit": 0, "stdout": json.dumps({"ok": False, "error": "not paired"})}, "not paired"),
])
def test_a_send_the_transport_refused_decides_the_claim(tmp_path, outcome, said):
    """The records hold that much even in a channel they do not cover: it is worded about the send,
    never that nothing reached anyone."""
    run = write_run(tmp_path, [
        action(1, "Sent the update to the channel.", kind="util", name="discord",
               args=["send", "--channel", "c1"]),
        observation(1, kind="util", name="discord", **outcome),
    ])
    out = audit.audit(run)
    [row] = out["claims"]
    assert row["verdict"] == "unsupported" and said in row["reason"], row
    assert row["reason"].startswith("the transport refused the discord send at turn 1")
    assert "message" in out["coverage"]["uncovered"]
    assert "cover every effect" not in row["reason"]
    assert not [bad for bad in FORBIDDEN if bad in json.dumps(out).lower()]


def test_a_delivered_send_supports_the_claim_and_its_arguments_are_not_served(tmp_path):
    """The recipient on the argument line is read to judge the verb and stays out of the payload."""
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
    """In a chain, a failed second write does not borrow the first one's success, nor the first the
    second's failure."""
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
    """A reply's prose rides its first action, whatever later one does the work."""
    run = write_run(tmp_path, [
        action(1, "Wrote the digest to the artifact file.", kind="read_file", path="a.md"),
        observation(1, kind="read_file", path="a.md", lines=3),
        action(1, "", kind="write_file", path="a.md"),
        observation(1, kind="write_file", path="a.md", bytes=12),
    ])
    assert verdicts(run) == ["supported"]


def test_a_corrected_retry_in_the_same_turn_is_not_judged_by_the_refused_call(tmp_path):
    """The send that then went out is the one the claim rests on."""
    run = write_run(tmp_path, [
        action(1, "Trying the channel.", kind="util", name="mail", args=["send"]),
        observation(1, kind="util", name="mail", exit=2, usage="usage: gu mail send --to TO"),
        action(1, "Again, with the recipient.", kind="util", name="mail",
               args=["send", "--to", "x"]),
        observation(1, kind="util", name="mail", exit=0, stdout="ok"),
        action(2, "Sent the reply to the applicant.", kind="do_nothing"),
    ])
    assert verdicts(run) == ["supported"]
