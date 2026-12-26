"""Every action kind's own example is a valid action: it is what a model is shown when its reply
fails validation."""

import jsonschema

from rsched.core.actionkinds import KINDS
from rsched.engine.actions.actionschema import ACTION_SCHEMA, example_action
from rsched.engine.actions.validate import validate_action


def test_schema_compiles_and_example_passes():
    jsonschema.Draft202012Validator.check_schema(ACTION_SCHEMA)
    obj = example_action()
    jsonschema.Draft202012Validator(ACTION_SCHEMA).validate(obj)
    assert validate_action(obj) == []


def test_every_kind_has_a_valid_example():
    from rsched.core.schema_guard import validate
    from rsched.engine.actions.schema.kindexamples import KIND_EXAMPLES
    assert set(KIND_EXAMPLES) == set(KINDS)
    for kind, example in KIND_EXAMPLES.items():
        assert example["kind"] == kind
        problems = validate(example, ACTION_SCHEMA) or validate_action(example)
        assert not problems, f"{kind}: {problems}"
