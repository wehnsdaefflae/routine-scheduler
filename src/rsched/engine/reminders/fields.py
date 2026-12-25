"""The two reminder side fields, `remind` and `remind_feedback`: their grammar and checks, and
how a payload is normalized. PURE — no loop, no store write. The checks run inside the
schema-retry cycle, so a malformed op never becomes a turn.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from rsched.core.ids import is_slug
from rsched.reminders import checks, store
from rsched.reminders.store import LABEL_HELP

if TYPE_CHECKING:
    from rsched.permissions.grantpolicy import GrantPolicy


def field_problems(action: dict, grants: GrantPolicy | None) -> list[str]:
    """Semantic checks for the two side fields (`validate.validate_action`).

    The capability check lives here, not in `GrantPolicy.deny`'s kind gate, because these
    fields ride EVERY kind, including the always-available ones that gate skips.
    """
    problems: list[str] = []
    if (op := action.get("remind")) is not None:
        problems += _remind_problems(op, grants)
    if (fb := action.get("remind_feedback")) is not None:
        # the capability gates the LAYER, not just the write: without it there is nothing to label
        if grants is not None and (denial := grants.reminder_denial("local")):
            problems.append(denial)
        else:
            problems += _feedback_problems(fb)
    return problems


def clipped(op: dict) -> tuple[dict, str]:
    """`op` with its caution CUT to the cap, and the notice that says so ("" when it fits).

    The cap bounds what a FIRE may show. It never refuses the op: the field rides its action at
    no turn cost, and a refusal would charge exactly the turn it exists to avoid.
    """
    written = op.get("description")
    notice = checks.clip_notice(written) if isinstance(written, str) else ""
    if not notice:
        return op, ""
    return {**op, "description": checks.clip_description(written)}, notice


def replay_key(field: str, payload: object) -> str:
    """One side field's payload as the replay ledger keeps it: a re-driven finish applies each
    payload once.
    """
    return json.dumps([field, payload], sort_keys=True)


def feedback_entries(written: object) -> list:
    """`remind_feedback`'s entries — one object reads as a list of one. The one definition,
    because a reader handling only the object leaves a multi-fire turn's labels unsettled.
    """
    return list(written) if isinstance(written, list) else [written]


def _remind_problems(op: object, grants: GrantPolicy | None) -> list[str]:
    if not isinstance(op, dict):
        return ['`remind` must be an object: {"op": "add|revise|delete", ...}']
    verb = str(op.get("op") or "")
    if verb not in ("add", "revise", "delete", "dead"):
        return ['`remind.op` must be "add", "revise", "delete" or "dead"']
    scope = str(op.get("scope") or "local")
    if scope not in store.SCOPES:
        return ['`remind.scope` must be "local" or "global"']
    problems: list[str] = []
    if grants is not None and (denial := grants.reminder_denial(scope)):
        return [denial]
    # the TRIGGER: omitted means `action`
    kind = store.DEFAULT_KIND if op.get("kind") is None else op.get("kind")
    if (p := checks.kind_problem(kind)) and verb != "delete":
        return [p]          # every further check depends on which moment this watches
    kind = kind if isinstance(kind, str) and kind in store.KINDS else store.DEFAULT_KIND
    # the TARGET: another routine's slug. Never with `revise` (a foreign hook's wording is its
    # holder's); `dead`/`delete` are the curator's disposal of a row there.
    if (target := op.get("target")) is not None:
        if verb == "revise":
            problems.append("`remind.target` belongs to `op=add` (setting a hook on another "
                            "routine) or to `op=dead`/`op=delete` (the curator retiring a row "
                            "in its store) — a foreign hook's WORDING is its holder's to "
                            "revise, which is what its disposition does")
        elif not is_slug(str(target or "")):
            problems.append("`remind.target` must be another routine's kebab-case slug — the "
                            "routine whose runs this hook fires in")
        elif scope == "global":
            problems.append("`remind.target` and `scope=global` are two different reaches: a "
                            "global reminder already reaches every routine it is curated for, "
                            "so a target would mean nothing")
    # `dead` names whose store, which row, and WHY (the reason is stored with the annotation).
    # The dial is asked engine-side (`write.curate`); only the grammar is settled here.
    if verb == "dead":
        if op.get("target") is None:
            problems.append("`remind.op=dead` needs the `target` whose store holds the row — "
                            "it retires a row in ANOTHER routine's store (your own reminder is "
                            "revised or deleted without a target)")
        if checks.description_problem(op.get("description"), cap=False):
            problems.append("`remind.op=dead` needs a `description`: the REASON the row is "
                            "retired, stored with the annotation so a later pass can read why")
    if verb == "add":
        # `cap=False` throughout this module: an over-long caution is `clipped`, never refused
        problems += [p for p in (checks.regex_problem(op.get("regex"), kind),
                                 checks.description_problem(op.get("description"),
                                                            cap=False)) if p]
        if scope == "global" and (p := checks.reach_problem(op.get("reach"))):
            problems.append(p)
    else:
        if not str(op.get("id") or "").strip():
            problems.append(f"`remind.op={verb}` needs the `id` of the reminder it changes")
        if op.get("regex") is not None and (p := checks.regex_problem(op["regex"], kind)):
            problems.append(p)
        if op.get("description") is not None and (
                p := checks.description_problem(op["description"], cap=False)):
            problems.append(p)
        if op.get("reach") is not None and (p := checks.reach_problem(op["reach"])):
            problems.append(p)
        if verb == "revise" and all(op.get(k) is None for k in ("regex", "description",
                                                                  "reach", "kind")):
            problems.append("`remind.op=revise` needs what changes: a new `regex`, "
                            "`description`, `kind` or `reach`")
    if scope == "local" and op.get("reach") is not None:
        problems.append("`remind.reach` belongs to a GLOBAL reminder — a local one reaches only "
                        "this routine")
    return problems


def _feedback_problems(fb: object) -> list[str]:
    """One entry, or a LIST when several reminders fired on one turn, each judged alone. The same
    id twice is refused: a label answers one fire once.
    """
    if isinstance(fb, list):
        problems = [p for entry in fb for p in _feedback_problems(entry)]
        ids = [str(e.get("id") or "") for e in fb if isinstance(e, dict)]
        if len(set(ids)) != len(ids):
            problems.append("`remind_feedback` names the same reminder twice — a label answers "
                            "one hold once; one entry per reminder that fired")
        return problems
    if not isinstance(fb, dict):
        return [('`remind_feedback` must be an object — {"id": "<reminder id>", '
                 '"label": "could_not|would_have|did|didnt"} — or a LIST of them when several '
                 'reminders fired on this turn')]
    problems = []
    if not str(fb.get("id") or "").strip():
        problems.append("`remind_feedback.id` must name the reminder whose fire you are "
                        "labelling")
    if str(fb.get("label") or "") not in store.LABELS:
        problems.append(f"`remind_feedback.label` must be one of {list(store.LABELS)} — "
                        f"{LABEL_HELP}")
    # the DISPOSITION rides the same field: a foreign hook's fire is when its usefulness shows
    if (disp := fb.get("disposition")) is not None and disp not in store.DISPOSITIONS:
        problems.append(f"`remind_feedback.disposition` must be one of "
                        f"{list(store.DISPOSITIONS)} — keep (leave it live), mute (silence it "
                        "for the rest of this run), remove (delete it, and its owner cannot set "
                        "that pattern on you again). It applies only to a hook ANOTHER routine "
                        "set on you")
    return problems
