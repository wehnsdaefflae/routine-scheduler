"""An `ask_user` may carry a proof per option, naming what will show that the answer was carried
out, and it reaches the decision record."""


import jsonschema

from ask_loops import ask_loop, pending_records
from helpers import run_context
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.schema import properties
from rsched.engine.actions.validate import validate_action
from rsched.engine.asks import batch
from rsched.engine.asks.protocol import handle_ask
from rsched.engine.observations.render import format_observation
from rsched.messages import proofs

TS = "20261121-070000"
PATCH = {"budgets": {"max_turns": 90}}
#: A patch-carrying ask offers exactly ONE option, whose text restates its own payload, so
#: a `config_patch_live` proof is keyed by that one option. A card offering alternatives beside a
#: single patch would apply that patch whichever alternative was picked.
LIVE = {"raise it to 90": {"predicate": "config_patch_live",
                           "reads": "routine.yaml budgets.max_turns",
                           "category": "operator_act"}}
#: The multi-option proof shape, which needs no patch: one entry per option, each with its own
#: predicate.
PICKED = {"keep": {"predicate": "schedule_unchanged", "reads": "routine.yaml schedule",
                   "category": "operator_act"},
          "drop": {"predicate": "schedule_cleared", "reads": "routine.yaml schedule",
                   "category": "operator_act"}}


def _ask(**fields) -> dict:
    return {"kind": "ask_user", "say": "asking", **fields}


def test_the_schema_carries_proof_on_a_single_ask_and_on_a_batch_entry():
    jsonschema.validate(_ask(question="Raise it?", options=["raise it to 90"],
                             config_patch=PATCH, proof=LIVE), ACTION_SCHEMA)
    jsonschema.validate(_ask(questions=[{"question": "Raise it?", "options": ["raise it to 90"],
                                         "config_patch": PATCH, "proof": LIVE}]), ACTION_SCHEMA)


def test_a_proof_reaches_the_record_every_option_open(make_routine):
    d = make_routine(slug="proofask")
    ctx = run_context(d, TS, turn=4)
    action = _ask(question="Raise the turn budget to 90?", options=["raise it to 90"],
                  config_patch=PATCH, proof=LIVE)
    assert validate_action(action) == []

    obs = handle_ask(ask_loop(ctx), action, poll_s=0.01)

    [record] = pending_records(d)
    assert {o: e["state"] for o, e in record["proof"].items()} == {"raise it to 90": proofs.OPEN}
    assert record["proof"]["raise it to 90"]["predicate"] == "config_patch_live"
    text = format_observation(obs)
    assert "PROOF: filed per option" in text and "daily sweep checks" in text


def test_an_unknown_predicate_is_filed_and_named_in_the_observation(make_routine):
    """Not refused — only that routine can compute it — but the run must hear that nobody here
    will ever read it, and that what the sweep records instead is its OWN word (D357)."""
    d = make_routine(slug="proofmine")
    ctx = run_context(d, TS, turn=4)
    mine = {o: {"predicate": "release_names_item", "reads": "CHANGELOG.md",
                "category": "routine_act"} for o in ("ship", "hold")}
    action = _ask(question="Ship 0.6? I recommend ship — holding costs a day.",
                  options=["ship", "hold"], proof=mine)
    assert validate_action(action) == []

    text = format_observation(handle_ask(ask_loop(ctx), action, poll_s=0.01))

    assert pending_records(d)[0]["proof"]["ship"]["state"] == proofs.OPEN
    assert "`release_names_item` is not a predicate this instance checks" in text
    assert "config_patch_live" in text and "SELF-ATTESTED" in text


def test_a_record_without_a_proof_is_unchanged(make_routine):
    d = make_routine(slug="proofnone")
    obs = handle_ask(ask_loop(run_context(d, TS, turn=4)), _ask(question="Fine?", options=["a", "b"]), poll_s=0.01)
    assert "proof" not in pending_records(d)[0]
    assert "PROOF" not in format_observation(obs)


def test_a_malformed_proof_is_refused_at_validation_naming_what_is_wrong():
    no_options = validate_action(_ask(question="Raise it?", config_patch=PATCH, proof=LIVE))
    assert any("keyed by OPTION" in p for p in no_options)

    missing = validate_action(_ask(question="Keep Tuesday?", options=["keep", "drop"],
                                   proof={"keep": PICKED["keep"]}))
    assert any("option 'drop' has no proof" in p for p in missing)

    thin = validate_action(_ask(question="Q?", options=["a"],
                                proof={"a": {"predicate": "x", "category": "someone"}}))
    assert any("reads" in p for p in thin)
    assert any("category 'someone'" in p for p in thin)


def test_the_field_description_states_the_all_or_nothing_rule_it_is_refused_by():
    """What the validator refuses, the field's own description has to say, or a caller loses the
    turn to a rule the contract never stated: a proof map covers all options or none, and each
    entry names every required field."""
    text = properties.PROOF_FIELD["description"]
    partial = validate_action(_ask(question="Keep Tuesday?", options=["keep", "drop"],
                                   proof={"keep": PICKED["keep"]}))
    assert partial, "a partial proof map is refused — the premise of this pin"
    assert "ALL options or none" in text and "REFUSED" in text
    for field in proofs.REQUIRED:
        assert f'"{field}"' in text, f"the shape must name {field}, which the refusal demands"


def test_config_patch_live_without_a_patch_is_refused():
    """The predicate would read negative forever, an alarm nothing caused."""
    problems = validate_action(_ask(question="Raise it?", options=["raise it to 90"],
                                    proof=LIVE))
    assert any("this question carries none" in p for p in problems)


def test_a_batch_carries_each_entrys_proof_and_says_so_once(make_routine):
    d = make_routine(slug="proofbatch")
    ctx = run_context(d, TS, turn=4)
    action = _ask(questions=[
        {"question": "Raise it?", "options": ["raise it to 90"], "config_patch": PATCH,
         "proof": LIVE},
        {"question": "Keep Tuesday? I recommend keep — dropping loses the slot.",
         "options": ["keep", "drop"]}])
    assert validate_action(action) == []

    obs = batch.handle(ask_loop(ctx), action, poll_s=0.01)

    by_q = {r["question"]: r for r in pending_records(d)}
    assert set(by_q["Raise it?"]["proof"]) == {"raise it to 90"}
    kept = next(q for q in by_q if q.startswith("Keep Tuesday?"))
    assert "proof" not in by_q[kept]
    assert format_observation(obs).count("PROOF:") == 1


def test_a_batch_refuses_a_proof_riding_the_action_instead_of_its_entry():
    problems = validate_action(_ask(proof=LIVE, questions=[
        {"question": "Raise it?", "options": ["raise it to 90"], "config_patch": PATCH}]))
    assert any("belong to EACH question" in p for p in problems)
