"""Parse an action reply through both layers the engine applies, schema and semantics."""

from __future__ import annotations

from rsched.core.schema_guard import SchemaViolation, parse_reply
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.validate import validate_action


def _parse_both_layers(text: str) -> dict:
    """Schema layer then per-kind semantic layer — the composition the engine's
    action_candidate performs (parse_reply no longer carries a semantic hook)."""
    obj = parse_reply(text, ACTION_SCHEMA)
    problems = validate_action(obj)
    if problems:
        raise SchemaViolation(problems)
    return obj
