"""The description a routine is created with, written by the system model from its task.

It never fails the creation it sits in: with no task, no model or no usable reply, the
description is the routine's name.
"""

from __future__ import annotations

import json
from itertools import islice

from rsched.config import ServerConfig
from rsched.endpoints.askjson import ask_json
from rsched.library.workflows import list_workflows

from .siblings import routine_configs

DESCRIBE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["description"],
    "properties": {"description": {"type": "string"}},
}

#: How many existing routines the prompt lists, so a large instance cannot blow it up.
MAX_SIBLINGS = 60


def generate_description(server: ServerConfig, *, name: str, instruction: str,
                         workflow_slug: str = "") -> str:
    """A few sentences for the person managing the routine: what one run produces, what it
    needs, what it changes outside itself, and which existing routines it depends on.
    """
    task = instruction.strip()
    if not task:
        return name
    wf_note = ""
    if workflow_slug:
        wf = next((w for w in list_workflows(server.libraries_home)
                   if w["slug"] == workflow_slug), None)
        if wf:
            wf_note = f"\nWORKFLOW PATTERN: {wf['slug']} — {wf['description']}"
    siblings = _sibling_catalog(server)
    sib_note = ("\n\nOTHER ROUTINES THAT ALREADY EXIST (name dependencies ONLY from these — "
                f"omit the dependencies sentence if none apply):\n{siblings}" if siblings else "")
    prompt = (
        "Write a COMPREHENSIVE description of the recurring LLM-agent routine below, for the "
        "person who manages it. Do NOT restate the name; describe what the routine actually does, "
        "as flowing prose (no headings, no bullet list). Cover, in this order and only where they "
        "apply:\n"
        "1. PURPOSE — what one run produces and why it matters.\n"
        "2. REQUIREMENTS — the permissions, secrets, inputs or external services it depends on.\n"
        "3. SIDE EFFECTS — what it writes, publishes, sends or changes OUTSIDE itself each run.\n"
        "4. DEPENDENCIES WITH OTHER ROUTINES — which existing routines it feeds, consumes from, "
        "or shares a store with.\n\n"
        f"ROUTINE NAME: {name}{wf_note}\n\nTASK:\n{task[:8000]}{sib_note}\n\n"
        "Keep it factual and specific — 3 to 6 sentences, at most ~700 characters. Reply with "
        "ONLY one JSON object matching this schema (no prose):\n" + json.dumps(DESCRIBE_SCHEMA)
    )
    obj, _why = ask_json(server, prompt, DESCRIBE_SCHEMA, purpose="Generate routine description")
    return str((obj or {}).get("description") or "").strip() or name


def _sibling_catalog(server: ServerConfig) -> str:
    """The routines that already exist, one line each, so a named dependency is a real one."""
    lines = []
    for slug, cfg in islice(routine_configs(server.routines_home), MAX_SIBLINGS):
        held = cfg.get("tags")
        tags = ", ".join(t for t in held if isinstance(t, str)) if isinstance(held, list) else ""
        lines.append(f"- {slug}: {cfg.get('name') or slug}" + (f" [{tags}]" if tags else ""))
    return "\n".join(lines)
