"""Parse an action reply through both layers the engine applies, schema and semantics."""

from __future__ import annotations

from rsched.engine.actions import validate_action
from rsched.engine.actionschema import ACTION_SCHEMA
from rsched.schema_guard import SchemaViolation, parse_reply


def _parse_both_layers(text: str) -> dict:
    """Schema layer then per-kind semantic layer — the composition the engine's
    action_candidate performs (parse_reply no longer carries a semantic hook)."""
    obj = parse_reply(text, ACTION_SCHEMA)
    problems = validate_action(obj)
    if problems:
        raise SchemaViolation(problems)
    return obj
