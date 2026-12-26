"""What a RUN puts on the hook stream: a reminder it writes, on itself or on a sibling, and a
message injected into it, each as one row recorded where it really happened."""

from __future__ import annotations

from helpers import reminder, set_capabilities
from reminder_builders import finish_run, run_with_reminders
from rsched.hooks import mirror as hookmirror
from rsched.hooks import store as hookstore
from rsched.messages.inbox import file_message
from rsched.reminders import liveset
from rsched.reminders import store as remstore
from scripted_endpoint import finish
from scripted_run import TS


def _remind(make_routine, scripted, **op):
    """Run a routine whose first action adds the reminder `op`: (its dir, the rows it left)."""
    d = make_routine(slug="remr")
    set_capabilities(d, reminders="local")
    finish_run(d, scripted, [
        {"say": "Noting.", "kind": "read_file", "path": "LEDGER.md",
         "remind": {"op": "add", "description": "it breaks the live page", **op}}, finish()])
    return d, [r for r in hookstore.read_hooks(d.parent) if r.source == "reminder"]


def test_a_reminder_write_is_one_hook_beside_its_store_row(make_routine, scripted):
    """The routine's own future runs are addressed as `self`, and the `action` kind is delivered
    as a hold."""
    d, [row] = _remind(make_routine, scripted, regex="^util:fs-ops mv ")
    assert row.trigger == {"kind": "match", "match": "action", "regex": "^util:fs-ops mv "}
    assert (row.addressee, row.delivery) == ("self", "hold_before_action")
    assert (row.payload["scope"], row.origin["routine"]) == ("local", "remr")
    assert [(r.id, r.regex, r.kind, r.scope) for r in remstore.load_local(d)[0]] == [
        (row.id, "^util:fs-ops mv ", "action", "local")]


def test_a_reminder_that_cannot_hold_is_recorded_as_a_turn_boundary_delivery(
        make_routine, scripted):
    """A `result` kind watches what already happened, and the row says so, or the stream could
    not answer which hooks can change what runs."""
    _d, [row] = _remind(make_routine, scripted, kind="result", regex="exit 137")
    assert (row.trigger["match"], row.delivery, row.holds()) == ("result", "turn_boundary", False)


def test_a_hook_set_on_a_sibling_is_addressed_to_that_routine(make_routine, scripted):
    """Spelling a self-hook as the routine's own slug would make it indistinguishable from one a
    sibling set."""
    other = make_routine(slug="other-routine")
    remstore.save_local(other, [reminder("rem-x", "^existing")], {})
    _d, [row] = _remind(make_routine, scripted, target="other-routine", regex="^util:git push")
    assert (row.addressee, row.origin["routine"]) == ("routine:other-routine", "remr")


def test_every_definition_a_run_would_hold_is_derivable_from_the_stream(make_routine, scripted):
    """The stream alone gives the same ids as the store the run wrote, with their kinds and the
    run that made them."""
    replies = [{"say": "Noting.", "kind": "read_file", "path": "LEDGER.md",
                "remind": {"op": "add", "kind": kind, "regex": regex, "description": "careful"}}
               for kind, regex in (("action", "^util:fs-ops mv "), ("result", "exit 137"))]
    d, _ep, _events = run_with_reminders(make_routine, scripted, [*replies, finish()])
    derived = liveset.definitions(d.parent, routine=d.name)
    assert {(v["kind"], v["regex"]) for v in derived.values()} == {
        ("action", "^util:fs-ops mv "), ("result", "exit 137")}
    assert all(v["created_run"] for v in derived.values())
    assert sorted(derived) == sorted(r.id for r in remstore.load_local(d)[0])


def test_a_stream_that_cannot_be_written_does_not_fail_the_reminder_write(
        make_routine, scripted, monkeypatch):
    """The reminder is the work and the row its record, so the run goes on and the store holds
    the reminder."""
    def boom(*_a, **_k):
        raise OSError("the control directory is read-only")

    monkeypatch.setattr(hookmirror, "record_reminder", boom)
    d, rows = _remind(make_routine, scripted, regex="^shell: rm ")
    assert rows == []
    assert [r.regex for r in remstore.load_local(d)[0]] == ["^shell: rm "]


def test_an_injected_message_is_recorded_where_it_enters_the_conversation(
        make_routine, scripted):
    """The inject route only queues a file, so the row is written on delivery: consumed once,
    addressed to the run, and identified by run and turn, so a replayed leg cannot count it
    twice."""
    d = make_routine(slug="injr")

    def message_arrives():
        file_message(d, "switch to their numbers", via="web")
        return {"say": "Looking again.", "kind": "read_file", "path": "LEDGER.md"}

    ep, events = finish_run(d, scripted, [
        {"say": "Working.", "kind": "read_file", "path": "LEDGER.md"}, message_arrives, finish()])

    [row] = [r for r in hookstore.read_hooks(d.parent) if r.source == "injection"]
    assert row.trigger == {"kind": "send", "via": "web"}
    assert (row.addressee, row.delivery, row.disposition) == (
        f"run:injr:{TS}", "turn_boundary", "settled")
    assert row.payload["text"] == "switch to their numbers"
    assert row.id == f"inj-injr:{TS}-t{row.origin['turn']}"
    assert [e["payload"]["text"] for e in events if e["type"] == "user_injection"] == [
        "switch to their numbers"]
    assert any("USER MESSAGE (injected mid-run):\nswitch to their numbers" in m["content"]
               for m in ep.calls[-1]["messages"] if isinstance(m.get("content"), str))
