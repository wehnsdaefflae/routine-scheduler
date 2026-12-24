"""The SEVERAL-questions-in-one-action fields as schema — `questions`, `blocks_work`, `proof`.

Its own module because `engine/actions/actionschema.py` is over the size bar (D212).

`questions` is ask_user's alone; its description stays clause-led (`ask_user: …`), as
`kindsurface._project_description` needs. Every per-question sub-field is declared on the ITEM,
because `additionalProperties: False` strips an undeclared sub-field SILENTLY; the ask grammar
(`engine/asks/askfields.py`) refuses what does not belong.

A batch is N records sharing a batch id in one action — one turn instead of N. It is NOT a
waiting mode: `mode: "blocking"` keeps its meaning and a batch is filed and carried on from.
"""

from __future__ import annotations

#: Several questions in ONE action — `decide`'s batch over one body of evidence, and
#: `ask_user`'s batch of decisions for the user.
QUESTIONS_FIELD = {
    "type": "array", "maxItems": 16,
    "items": {"type": "object", "additionalProperties": False, "properties": {
        "question": {"type": "string", "description": "what to decide"},
        "options": {"type": "array", "items": {"type": "string"}},
        # ask_user's per-question fields mean what the same-named top-level field means;
        # declared here only so they are not stripped.
        "default": {"type": "string"},
        "request": {"type": "string"},
        "config_patch": {"type": "object"},
        "blocks_work": {"type": "boolean"},
        "proof": {"type": "object"},
        "supersedes": {"type": "array", "items": {"type": "string"}}}},
    "description": "ask_user: SEVERAL questions in ONE action, each entry carrying for "
                   "itself what a single ask carries — one decision record each, sharing "
                   "a batch id. Not a waiting mode: a batch is filed and you carry on",
}

#: `supersedes`' ask_user clause, appended to the report field it shares (`engine/asksupersede`).
SUPERSEDES_ASK = (" · ask_user: OPTIONAL — open decision qids this question REPLACES, yours or "
                  "another routine's you found wrong. Yours are withdrawn now; another's when "
                  "the user accepts yours. Never ask them to decline a card")


def batch_brief(batch: list) -> str:
    """A `questions` batch's one-line brief (`actionschema.brief_value`).

    A batch has no top-level `question`, so the first question plus the count stands in.
    """
    first = batch[0] if batch and isinstance(batch[0], dict) else {}
    return f"{first.get('question') or ''} (+{len(batch) - 1} more)"


#: The CLASS claim — the run's own override of what the subject already decided.
BLOCKS_WORK_FIELD = {
    "type": "boolean",
    "description": "ask_user: OPTIONAL — this question is BLOCKING: without this answer the "
                   "run cannot do the work it was fired to do. It overrides the class the "
                   "subject sets (an access `request` blocking, a plain question closing). NOT "
                   "`mode`, which makes your process WAIT — marking a question blocking "
                   "suspends nothing",
}


#: D220: what would show each option's answer was CARRIED OUT (`engine/asks/askproof.py`). Only the
#: registry's one predicate is named, because a run choosing one reads this and nothing else.
PROOF_FIELD = {
    "type": "object",
    "description": "ask_user: OPTIONAL, ALL options or none — what shows each answer was "
                   'CARRIED OUT: {"<option>": {"predicate": "<id>", "reads": "<what>", '
                   '"category": "routine_act|operator_act"}}. Partial, or missing a field, is '
                   "REFUSED. Open until one holds; `config_patch_live` is checked for you, "
                   "other ids yours to show",
}
