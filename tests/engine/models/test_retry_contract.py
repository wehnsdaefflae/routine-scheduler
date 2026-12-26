"""A run whose prompt holds only the field index is told the full action contract before the first
request that goes out without a schema, whatever dropped it: a last retry, a recalled rejection, a
failover or a takeover to a plain endpoint. Once, without rewriting the prefix, and never after the
correction it stands beside (F903)."""

from __future__ import annotations

import copy
import json

import pytest

from chain_registry import ChainRegistry
from loop_endpoints import FakeEndpoint, FakeRegistry, fake_loop
from rsched.endpoints import failover
from rsched.endpoints.base import Completion, EndpointError
from rsched.engine.models.completion import next_action
from rsched.engine.prompt import schemaindex

VALID = {"kind": "read_file", "say": "Read the recipe.", "path": "main.md"}
INVALID = {"kind": "util", "say": "Missing the utility name."}
OTHER_INVALID = {"kind": "write_file", "say": "Missing the contents.", "path": "x"}


class RecordingEndpoint(FakeEndpoint):
    def __init__(self, completions, *, mode="json_schema"):
        super().__init__(completions)
        self.schema_mode = mode
        self.requests = []

    def complete(self, messages, **kwargs):
        self.requests.append((copy.deepcopy(messages), kwargs.get("schema")))
        return super().complete(messages, **kwargs)


def contract_notes(messages):
    return [m["content"] for m in messages
            if m["content"].startswith("ENGINE NOTE: this turn is served without")]


def prepare(loop, *, index=True):
    loop._schema_is_index = index
    loop._schema_contract_sent = False
    body = (schemaindex.index(["util", "read_file", "write_file"]) if index
            else schemaindex.full(loop.action_schema))
    loop.messages = [{"role": "user", "content": "kickoff\n" + body}]
    return copy.deepcopy(loop.messages[0])


@pytest.mark.parametrize("cause", ["invalid", "empty"])
@pytest.mark.parametrize("index", [True, False])
def test_last_attempt_gets_the_contract_before_the_schema_free_request(
        make_routine, cause, index):
    """Two bad replies cost the grammar on the third. A run whose prompt states the contract already
    gets no note, and the note outlives the clean-up of the retry debris."""
    replies = ([INVALID, OTHER_INVALID] if cause == "invalid" else
               [Completion(text="", usage={}), Completion(text="", usage={})])
    endpoint = RecordingEndpoint([*replies, VALID])
    loop = fake_loop(make_routine, FakeRegistry(endpoint, main_name=f"retry-{cause}-{index}"))
    prefix = prepare(loop, index=index)
    try:
        action, _ = next_action(loop)
    finally:
        failover.reset()
    assert action == VALID
    assert len(endpoint.requests) == 3
    assert [schema is None for _, schema in endpoint.requests] == [False, False, True]
    for position, (messages, _) in enumerate(endpoint.requests):
        assert messages[0] == prefix, "contract recovery must not rewrite the cached prefix"
        expected = int(index and position == 2)
        assert len(contract_notes(messages)) == expected
    notes = contract_notes(loop.messages)
    assert len(notes) == int(index), "the contract must survive removal of retry debris"
    if index:
        assert json.dumps(loop.action_schema, indent=1, ensure_ascii=False) in notes[0]


def test_recalled_error_gets_the_contract_on_the_second_attempt_and_only_once(make_routine):
    """A rejection the run has earned before drops the grammar at once."""
    endpoint = RecordingEndpoint([INVALID, VALID, INVALID, VALID, VALID])
    loop = fake_loop(make_routine, FakeRegistry(endpoint, main_name="recalled-contract"))
    prefix = prepare(loop)
    try:
        first, _ = next_action(loop)
        loop.ctx.turn += 1
        second, _ = next_action(loop)
        loop.ctx.turn += 1
        third, _ = next_action(loop)
    finally:
        failover.reset()
    assert first == second == third == VALID
    assert [schema is None for _, schema in endpoint.requests] == [
        False, False, False, True, False]
    assert all(messages[0] == prefix for messages, _ in endpoint.requests)
    assert [len(contract_notes(messages)) for messages, _ in endpoint.requests] == [
        0, 0, 0, 1, 1]
    assert len(contract_notes(loop.messages)) == 1


def test_the_contract_note_never_displaces_the_correction_from_the_end(make_routine):
    """The contract arrives BEFORE this turn's debris, so the correction stays last."""
    endpoint = RecordingEndpoint([INVALID, VALID, INVALID, VALID, VALID])
    loop = fake_loop(make_routine, FakeRegistry(endpoint, main_name="contract-order"))
    prepare(loop)
    try:
        for _ in range(3):
            assert next_action(loop)[0] == VALID
            loop.ctx.turn += 1
    finally:
        failover.reset()
    carrying = [messages for messages, _ in endpoint.requests if contract_notes(messages)]
    assert len(carrying) == 2, "only the requests from the contract onward carry it"
    assert "was not a valid action" in carrying[0][-1]["content"]
    note_at = [i for i, m in enumerate(carrying[0]) if m["content"] in contract_notes(carrying[0])]
    debris_at = [i for i, m in enumerate(carrying[0])
                 if "was not a valid action" in str(m["content"])]
    assert note_at[0] < debris_at[0], "the contract is posted before the turn's debris block"


def test_mid_turn_failover_to_a_plain_endpoint_gets_the_contract(make_routine):
    """The switch happens inside the turn, after its head was checked."""
    head = RecordingEndpoint([EndpointError("head: HTTP 503 overloaded")])
    tail = RecordingEndpoint([VALID], mode="none")
    loop = fake_loop(make_routine, ChainRegistry(head, tail, name="plain-contract"))
    prefix = prepare(loop)
    try:
        action, _ = next_action(loop)
    finally:
        failover.reset()
    assert action == VALID
    assert len(head.requests) == len(tail.requests) == 1
    assert not contract_notes(head.requests[0][0])
    assert tail.requests[0][0][0] == prefix
    assert len(contract_notes(tail.requests[0][0])) == 1
    assert len(contract_notes(loop.messages)) == 1


def test_a_takeover_by_a_plain_endpoint_gets_the_contract(make_routine):
    """The uncensored model is the likeliest to need it: its endpoint often refuses a response
    format, and the prompt was composed for the ordinary chain."""
    plain = RecordingEndpoint([VALID, VALID], mode="none")
    loop = fake_loop(make_routine, FakeRegistry(RecordingEndpoint([VALID]), plain,
                                                main_name="takeover-contract"))
    prefix = prepare(loop)
    loop.ctx.takeover_left = 2
    try:
        assert next_action(loop)[0] == next_action(loop)[0] == VALID
    finally:
        failover.reset()
    assert [messages[0] for messages, _ in plain.requests] == [prefix, prefix]
    assert [len(contract_notes(messages)) for messages, _ in plain.requests] == [1, 1]
