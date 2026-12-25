"""The system prompt as ordered `(name, text)` SECTIONS, and the kickoff message.

Composed ONCE at run start; the message list then grows turn by turn, and the composed prompt
is a caching contract nothing rewrites. The sections are named so the run record can measure
each (`segments.py`). Their bodies are written elsewhere: the harness contract in `harness.py`,
the action schema in `schemaindex.py`, CAPABILITIES in `capabilities.py`, the state digest in
`digest.py`.
"""

from __future__ import annotations

import json

from rsched.engine.actions.actionschema import example_action
from rsched.engine.actions.kindsurface import effective_kinds, schema_for_kinds
from rsched.engine.loop.run_context import RunContext
from rsched.runs.runkind import is_conversation

from . import schemaindex
from .capabilities import capabilities_digest
from .harness import harness_contract


def system_sections(ctx: RunContext, workflow_body: str, instruction: str,
                    digest: str, inbox_msgs: list[str],
                    allowed_kinds: set[str] | None = None,
                    report_msgs: list[str] | None = None) -> list[tuple[str, str]]:
    """The composed system prompt as `(name, text)` sections, in prompt order — what
    `join_sections` joins, and what the run record measures section by section.
    """
    # The schema is PROJECTED onto the kinds this run may emit, like every kind-keyed section.
    kinds = effective_kinds(allowed_kinds, ctx.grants)
    projection = schema_for_kinds(kinds, reminders=bool(ctx.grants and ctx.grants.reminders_on))
    sections = [
        ("harness", harness_contract(ctx, kinds)),
        # Only the compact FIELD INDEX where the wire enforces the schema itself.
        ("schema", schemaindex.section(projection, kinds, ctx)),
        ("example", "# EXAMPLE of a valid reply\n"
         + json.dumps(example_action(), indent=1, ensure_ascii=False)),
        ("workflow", "# WORKFLOW (the control flow you follow)\n" + workflow_body.strip()),
    ]
    # A routine's task is its recipe, so no instruction section; a SUBRUN's instruction is its
    # brief, and a CONVERSATION's is its first message — both carry it.
    if ctx.depth > 0 or (is_conversation(ctx) and instruction.strip()):
        sections.append(("instruction", "# INSTRUCTION (your assigned task)\n"
                         + instruction.strip()))
    sections.append(("capabilities", "# CAPABILITIES (what this run can actually use)\n"
                     + capabilities_digest(ctx, allowed_kinds)))
    sections.append(("digest", "# STATE DIGEST (fresh at run start)\n" + digest))
    if inbox_msgs:
        joined = "\n\n".join(f"--- message {i + 1} ---\n{m}" for i, m in enumerate(inbox_msgs))
        sections.append(("messages", "# MESSAGES FROM THE USER (consume now)\n" + joined))
    if report_msgs:
        # No standing prose: the `report` contract is in the harness already.
        sections.append(("reports", "# REPORTS ADDRESSED TO YOU (consume now)\n"
                         + "\n\n".join(report_msgs)))
    return sections


def join_sections(sections: list[tuple[str, str]]) -> str:
    """The system message's content: the section texts, a blank line between them."""
    return "\n\n".join(text for _name, text in sections)


def build_system_prompt(ctx: RunContext, workflow_body: str, instruction: str,
                        digest: str, inbox_msgs: list[str],
                        allowed_kinds: set[str] | None = None,
                        report_msgs: list[str] | None = None) -> str:
    """`system_sections`, joined — the whole system prompt as one string."""
    return join_sections(system_sections(ctx, workflow_body, instruction, digest, inbox_msgs,
                                         allowed_kinds, report_msgs))


def kickoff_message(ctx: RunContext) -> str:
    """The first user message of a fresh run — "start working, here is what a reply is".

    It says what the FIRST TURN is (one step, not a plan) without denying chaining — the last
    instruction before the first action must not contradict the harness contract.
    """
    return (f"Begin run {ctx.run_id}. Nothing has been executed yet — the workflow starts now, "
            "at step 1. Reply with your first actual step as a JSON action object (not a plan, "
            "not a summary, not a finish) — or, if the first few steps are independent and you "
            "already know them, chain them in that one reply.")
