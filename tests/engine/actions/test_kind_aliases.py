"""`websearch` and `code_search` as action kinds: a spelling of the util call. The call lands as
the util action it names, and its transcript event, never its payload, says how it was spelled."""

from __future__ import annotations

import json

import jsonschema
import pytest

from helpers import server_for
from rsched.core.actionkinds import BACKGROUNDABLE_KINDS, KINDS
from rsched.endpoints.base import Completion
from rsched.engine.actions import eventmarks, executor, kindaliases
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.kindaliases import ALIAS_KINDS, SPELLINGS, rewrite, spelled_kind
from rsched.engine.actions.kindsurface import effective_kinds, schema_for_kinds
from rsched.engine.actions.schema.kindexamples import KIND_EXAMPLES
from rsched.engine.actions.validate import KIND_FIELDS, normalize_action, validate_action
from rsched.engine.loop.history import replay_messages
from rsched.engine.loop.runtime import run_routine
from rsched.execution import utils_run
from rsched.runs.transcript import read_events
from rsched.utils import catalog, library
from scripted_endpoint import finish, util


def test_both_spellings_are_in_the_schemas_enum():
    """The enum is what a wire-enforcing provider's grammar is built from, so it is the part a
    caller can see (D290)."""
    assert "websearch" in KINDS
    assert "code_search" in KINDS
    enum = ACTION_SCHEMA["properties"]["kind"]["enum"]
    assert "websearch" in enum and "code_search" in enum


@pytest.mark.parametrize("kind", sorted(ALIAS_KINDS))
def test_an_alias_kind_is_rewritten_into_the_util_call_the_run_meant(kind):
    action = {"say": "x", "kind": kind, "args": ["three distinctive terms"]}
    out = normalize_action(action)
    assert out["kind"] == "util", out
    assert out["name"] == ALIAS_KINDS[kind]
    assert out["args"] == ["three distinctive terms"]
    assert validate_action(out) == [], "the rewritten action must be an ordinary valid util call"


def test_the_hyphenated_spelling_is_accepted():
    """`code-search` cannot be a kind, which carries no hyphen, and need not be: the rewrite runs
    first."""
    out = normalize_action({"say": "x", "kind": "code-search", "args": ["needs_you", "src/"]})
    assert out["kind"] == "util" and out["name"] == "code-search"
    assert out["args"] == ["needs_you", "src/"]


def test_a_single_string_payload_is_read_as_one_argument():
    """A query is one string, and a model writing a one-field action writes it as one."""
    out = normalize_action({"say": "x", "kind": "websearch", "args": "one whole query"})
    assert out["args"] == ["one whole query"]


@pytest.mark.parametrize("field", ["query", "pattern", "prompt"])
def test_the_obvious_payload_field_names_are_tolerated(field):
    """Undeclared by the schema, so they would be stripped and the call would run EMPTY. The
    rewrite happens before the stripping, which is the only reason tolerance is possible."""
    out = normalize_action({"say": "x", "kind": "websearch", field: "the actual query"})
    assert out["kind"] == "util" and out["args"] == ["the actual query"]
    assert field not in out


def test_an_alias_with_no_payload_is_left_alone_so_the_retry_cycle_corrects_it():
    """The decline that makes tolerance safe: a rewrite here would run `gu websearch` with no
    query — exit 2, one real turn. Left alone, the validator names the missing field inside the
    schema-retry cycle, which costs none."""
    out = normalize_action({"say": "x", "kind": "websearch"})
    assert out["kind"] == "websearch", "an unrewritable alias must not become a util call"
    problems = validate_action(out)
    assert problems and any("args" in str(p) for p in problems), problems


def test_the_timeout_and_background_flags_survive_the_rewrite():
    out = normalize_action({"say": "x", "kind": "websearch", "args": ["q"],
                            "timeout_s": 60, "background": True})
    assert out["timeout_s"] == 60 and out["background"] is True
    assert validate_action(out) == []


def test_a_side_field_survives_the_rewrite():
    """`note`, `remind` and `role_swap` ride EVERY kind and are filed by the engine, not by the
    handler — losing one to a rewrite would silently drop a run's own record."""
    out = normalize_action({"say": "x", "kind": "websearch", "args": ["q"],
                            "note": "what this search was for"})
    assert out["note"] == "what this search was for"


# ---- the two existing invariants this kind category collides with --------------------------


@pytest.mark.parametrize("kind", sorted(ALIAS_KINDS))
def test_an_alias_kind_may_defer_because_the_util_call_it_becomes_may(kind):
    """A search is exactly the fetch a run should background, so the flag must be allowed."""
    assert kind in BACKGROUNDABLE_KINDS
    assert "background" in KIND_FIELDS[kind][1]
    assert normalize_action(KIND_EXAMPLES[kind])["kind"] in executor.DISPATCH


@pytest.mark.parametrize("kind", sorted(ALIAS_KINDS))
def test_the_kinds_own_example_is_a_valid_action_and_rewrites(kind):
    """`KIND_EXAMPLES` is what a weak model is shown when its reply fails validation, so the
    example must be valid BEFORE the rewrite as well as after it."""
    jsonschema.Draft202012Validator(ACTION_SCHEMA).validate(KIND_EXAMPLES[kind])
    assert validate_action(normalize_action(KIND_EXAMPLES[kind])) == []


# ---- availability: an alias rides the util kind, never its own grant -----------------------


def test_a_workflow_that_may_call_utils_may_spell_it_either_way():
    """The alias is a spelling of a call the workflow already permits, so it needs no entry of its
    own in the workflow's `tools:`."""
    kinds = effective_kinds({"util", "read_file", "finish"})
    assert "websearch" in kinds and "code_search" in kinds


def test_a_workflow_that_may_not_call_utils_may_not_spell_it_at_all():
    """The other direction is the one that must not fail open: the alias is a util call, so a
    run that may not make one may not make it under another name either."""
    kinds = effective_kinds({"read_file", "write_file", "finish"})
    assert "websearch" not in kinds and "code_search" not in kinds


def test_the_projection_carries_the_alias_kinds_fields():
    """A restricted run's schema must still accept the alias's own example."""
    schema = schema_for_kinds({"util", "websearch", "finish"})
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(KIND_EXAMPLES["websearch"])


# ---- the map itself ------------------------------------------------------------------------


def test_every_alias_names_a_real_kind_and_every_spelling_resolves():
    assert set(ALIAS_KINDS) <= set(KINDS), "an alias kind the enum does not carry is unreachable"
    assert set(ALIAS_KINDS) <= set(SPELLINGS)
    for name in SPELLINGS.values():
        assert name and " " not in name


def test_rewrite_leaves_every_other_kind_untouched():
    """A diagnosis or a rewrite that fires on ordinary actions teaches the model to ignore it —
    `diagnosis.field_shift_diagnosis` says the same of its own signature."""
    for kind in ("util", "script", "shell", "read_file", "finish", "report", "llm"):
        assert rewrite({"say": "x", "kind": kind, "name": "n", "args": ["a"]}) is None


def _reply(*actions):
    text = "\n".join(json.dumps(a) for a in actions[:-1])
    return Completion(text=text, parsed=actions[-1], usage={"in": 1, "out": 1})


def _run(make_routine, scripted, monkeypatch, replies, slug):
    monkeypatch.setattr(library, "exists", lambda home, name: True)
    monkeypatch.setattr(catalog, "list_utils", lambda home: [])
    monkeypatch.setattr(utils_run, "run_util", lambda home, name, args, **_kw: (0, "hit", ""))
    d = make_routine(slug=slug)
    scripted(replies)
    status, run_dir = run_routine(d, server_for(d), run_ts="20261121-090000")
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    return [e for e in events if e["type"] == "assistant_action"]


def test_each_element_of_a_chain_carries_its_own_spelling(make_routine, scripted, monkeypatch):
    """A chain of an alias, a plain util call and the hyphenated alias: three util events, and
    only the two aliases marked — each with its OWN kind, so no single slot could have served."""
    landed = _run(make_routine, scripted, monkeypatch, [
        _reply({"say": "s", "kind": "websearch", "args": ["three terms"]},
               util("page-fetch", ["https://example.org"]),
               {"say": "s", "kind": "code-search", "args": ["needle", "src/"]}),
        finish()], "spelled1")
    assert [e["payload"]["kind"] for e in landed] == ["util", "util", "util", "finish"]
    assert [e["payload"].get("name") for e in landed[:3]] == ["websearch", "page-fetch",
                                                              "code-search"]
    assert [e.get("spelled") for e in landed] == ["websearch", None, "code_search", None]
    assert all("spelled" not in e["payload"] for e in landed)


def test_the_same_call_written_as_a_util_lands_unmarked(make_routine, scripted, monkeypatch):
    """Two turns making one call, spelled two ways: identical payloads, one mark."""
    landed = _run(make_routine, scripted, monkeypatch, [
        util("websearch", ["q"], say="s"), {"say": "s", "kind": "websearch", "query": "q"},
        finish()], "spelled2")
    assert "spelled" not in landed[0]
    assert landed[1]["spelled"] == "websearch"
    assert landed[0]["payload"] == landed[1]["payload"]


def test_a_replayed_leg_hands_back_the_util_call_alone(make_routine, scripted, monkeypatch):
    d = make_routine(slug="spelled3")
    monkeypatch.setattr(library, "exists", lambda home, name: True)
    monkeypatch.setattr(catalog, "list_utils", lambda home: [])
    monkeypatch.setattr(utils_run, "run_util", lambda home, name, args, **_kw: (0, "hit", ""))
    scripted([{"say": "s", "kind": "websearch", "args": ["q"]}, finish()])
    _status, run_dir = run_routine(d, server_for(d), run_ts="20261121-090100")
    messages, _turn, _records = replay_messages(read_events(run_dir / "transcript.jsonl")[0])
    first = json.loads(next(m["content"] for m in messages if m["role"] == "assistant"))
    assert first["kind"] == "util" and "spelled" not in first


def test_the_mark_names_the_kind_and_declines_what_is_not_rewritten():
    assert spelled_kind({"kind": "code-search", "args": ["x"]}) == "code_search"
    assert spelled_kind({"kind": "websearch", "args": ["x"]}) == "websearch"
    assert spelled_kind({"kind": "websearch"}) is None          # no payload: not rewritten
    assert spelled_kind({"kind": "util", "name": "websearch", "args": ["x"]}) is None
    marked = kindaliases.stamp({"kind": "util", "name": "websearch"},
                               written={"kind": "websearch", "args": ["x"]})
    assert marked == {"kind": "util", "name": "websearch"}      # a plain dict to every reader
    assert json.loads(json.dumps(marked)) == dict(marked)
    assert eventmarks.of(marked) == {"spelled": "websearch"}
    assert eventmarks.of(dict(marked)) == {}
