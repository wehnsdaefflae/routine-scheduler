"""The prompt states the action contract as a compact field INDEX where the wire enforces the schema,
and as the full dump where nothing does. A chain counts as enforcing only when every member does,
and a turn that is served without a grammar all the same is sent the whole contract, once."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from loop_endpoints import FakeEndpoint, FakeRegistry, fake_loop
from prompt_loops import prompt_ctx
from rsched.core.actionkinds import KINDS
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.kindsurface import schema_for_kinds
from rsched.engine.actions.validate import KIND_FIELDS
from rsched.engine.context import contractnote
from rsched.engine.models import serving
from rsched.engine.prompt import schemaindex
from rsched.engine.prompt.composer import system_sections
from rsched.permissions.grantpolicy import GrantPolicy

REF = SimpleNamespace(endpoint="ep", model="m", name="M")


def _endpoint(mode: str | None = None):
    """An endpoint as the predicate reads it; without a mode it is the Anthropic wire, which has
    no such attribute."""
    return SimpleNamespace(**({} if mode is None else {"schema_mode": mode}))


class _Registry:
    """Every role on one endpoint of `mode`, but for `uncensored` where a mode is given for it."""

    def __init__(self, mode: str | None, *, uncensored: str | None = None):
        self.mode, self.uncensored = mode, uncensored or mode

    def for_model_chain(self, kind, _models, _efforts):
        return [(_endpoint(self.uncensored if kind == "uncensored" else self.mode), REF)]


@pytest.fixture
def composed(make_routine, tmp_path):
    """`composed(registry)`: the run context of a routine granted every kind."""
    def _composed(registry):
        ctx = prompt_ctx(make_routine, tmp_path)
        ctx.registry = registry
        ctx.grants = GrantPolicy(actions=frozenset(KINDS), reminders="local")
        return ctx
    return _composed


def _schema_section(ctx) -> str:
    return dict(system_sections(ctx, "## Run flow", "task", "", []))["schema"]


# --- the predicate -------------------------------------------------------------------

@pytest.mark.parametrize(("mode", "carries"), [
    (None, True),
    ("json_schema", True),
    ("none", False),
])
def test_which_wires_carry_the_schema_prose(mode, carries):
    """The Anthropic wire carries it always, as a tool's input schema."""
    assert schemaindex.carried_on_the_wire(_endpoint(mode)) is carries


def test_one_unenforced_chain_member_disqualifies_the_whole_chain():
    """A failover happens mid-turn, and the composed prompt cannot be rewritten for it."""
    good = (_endpoint("json_schema"), REF)
    bad = (_endpoint("none"), REF)
    assert schemaindex.chain_carries([good, good]) is True
    assert schemaindex.chain_carries([good, bad]) is False
    assert schemaindex.chain_carries([]) is False


@pytest.mark.parametrize(("main", "uncensored", "enforces"), [
    ("json_schema", "none", True), ("none", "json_schema", False)])
def test_the_uncensored_chain_does_not_decide_the_prompt(composed, main, uncensored, enforces):
    """The takeover is rare and visible when it happens, so an engine note serves it; weighing it
    here would keep the dump in every routine whose uncensored model refuses a grammar."""
    ctx = composed(_Registry(main, uncensored=uncensored))
    assert schemaindex.wire_enforces(ctx) is enforces


def test_a_chain_that_cannot_be_read_gets_the_full_contract(composed):
    """A wrong guess the other way would leave a run with neither a grammar nor a contract."""
    assert schemaindex.wire_enforces(composed(None)) is False
    assert schemaindex.wire_enforces(object()) is False


# --- the turn that arrives with no grammar -------------------------------------------

class _Loop:
    def __init__(self, **fields):
        self.action_schema = {"type": "object", "properties": {}}
        self.messages: list[dict] = []
        self.__dict__.update(fields)


@pytest.mark.parametrize(("fields", "mode", "needed"), [
    ({"_schema_is_index": True}, "json_schema", False),
    ({"_schema_is_index": True}, None, False),
    ({"_schema_is_index": True}, "none", True),
    ({"_schema_is_index": True, "_schema_off": True}, "json_schema", True),
    ({"_schema_is_index": True, "_shed_schema_turns": 1}, "json_schema", True),
    ({"_schema_is_index": False}, "none", False),
    ({"_schema_is_index": True, "messages": [{"content": contractnote.OPENING + "\n{}"}]},
     "none", False),
])
def test_when_a_turn_needs_the_contract_appended(fields, mode, needed):
    """Only a run that was given the index, on a turn without a grammar, whose prompt does not hold it."""
    assert schemaindex.turn_needs_the_contract(
        _Loop(**fields), _endpoint(mode), 100_000) is needed


@pytest.mark.parametrize("takeover", [False, True], ids=["the ordinary chain", "a takeover"])
def test_the_head_of_a_turn_sends_the_whole_projection_once(make_routine, takeover):
    """Whichever chain serves it. A definition is never unloaded after the run has used it, and
    sending it again every turn would be the cost the index removes."""
    head = FakeEndpoint([])
    loop = fake_loop(make_routine, FakeRegistry(head, FakeEndpoint([]), main_name="contract"))
    for endpoint in (head, loop.ctx.registry.unc_ep):
        endpoint.schema_mode = "none"
    loop.action_schema = schema_for_kinds(["util", "finish"], reminders=False)
    loop._schema_is_index = True
    for _turn in range(2):
        loop.ctx.takeover_left = int(takeover)
        serving.serve_turn_head(loop)
    [note] = [m["content"] for m in loop.messages if m["content"].startswith("ENGINE NOTE:")]
    assert json.dumps(loop.action_schema, indent=1, ensure_ascii=False) in note


# --- what the index must still carry -------------------------------------------------

def test_the_index_names_every_kind_and_its_own_fields():
    """The action schema is flat, so nothing in the enforced object says which field belongs to which
    kind. A universal one is stated once."""
    text = schemaindex.index(list(KINDS))
    for kind in KINDS:
        assert f"`{kind}`" in text
    assert "`util`: name" in text
    assert "`write_file`: path content" in text
    assert text.count("say") == 1


def test_the_index_is_projected_like_the_schema():
    """A run reads only the kinds it may emit."""
    text = schemaindex.index(["util", "finish"])
    assert "`util`" in text and "`finish`" in text
    assert "`shell`" not in text


def test_the_index_is_an_order_of_magnitude_smaller_than_the_dump():
    """The saving is what the index is for."""
    full = schemaindex.full(schema_for_kinds(None, reminders=True))
    index = schemaindex.index(list(KINDS))
    assert len(index) < len(full) / 10


# --- the composed section ------------------------------------------------------------

def test_the_composed_section_is_the_index_on_an_enforcing_wire(composed):
    """No JSON object, and none of the description prose."""
    schema = _schema_section(composed(_Registry("json_schema")))
    assert schema.startswith("# ACTION SCHEMA (your every reply matches this)")
    assert "- `util`: name" in schema
    assert '"properties"' not in schema
    assert len(schema) < 4000, f"the section is {len(schema)} chars — the dump is still in it"


def test_the_composed_section_is_the_full_dump_on_an_unenforced_wire(composed):
    """The descriptions verbatim, and the kinds named."""
    schema = _schema_section(composed(_Registry("none")))
    assert '"properties"' in schema, "a wire that enforces nothing must carry the contract"
    parsed = json.loads(schema.split("\n", 1)[1])
    assert parsed["properties"]["say"] == ACTION_SCHEMA["properties"]["say"]
    assert set(parsed["properties"]) >= {"say", "kind", "name", "path"}
    assert parsed["properties"]["kind"]["enum"], "the dump must still name the kinds"


def test_the_enforced_object_and_the_index_come_from_one_source():
    """A kind in one is a kind in the other."""
    projection = schema_for_kinds(["util", "finish", "read_file"], reminders=False)
    enum = set(projection["properties"]["kind"]["enum"])
    text = schemaindex.index(sorted(enum))
    for kind in enum:
        assert f"`{kind}`" in text
    assert set(KIND_FIELDS) >= enum
