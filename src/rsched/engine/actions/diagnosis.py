"""What a REJECTED action was, beyond the schema's own problem lines: a kind that is really a
field or a util, a whole-object field shift, what the fields a problem names are for — and which
util a rejected util call is counted against.

Every diagnosis returns "" when it has nothing specific to say: one that fires on ordinary
mistakes teaches the model to ignore it. A field's description is quoted from `ACTION_SCHEMA` at
call time, never copied, so a correction cannot drift from the contract it corrects against.
`could_be_util` is shared by the telemetry guard and the diagnoses, so they cannot disagree.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rsched.core.actionkinds import KINDS, PSEUDO_UTILS
from rsched.utils import library

from .actionschema import ACTION_SCHEMA

if TYPE_CHECKING:
    from rsched.permissions.grantpolicy import GrantPolicy

#: How much of a field's own description a correction quotes — its first sentence, capped, so a
#: paragraph-long description does not bury the problem lines.
HELP_CHARS = 260
#: The same cap where the field was written as a KIND: the quote sits inside one sentence there.
UNKIND_HELP_CHARS = 200

#: At most this many fields are explained in one correction; listing every shifted field
#: teaches nothing.
MAX_FIELDS = 2

#: A name that could BE a util: kebab-case with at least one LETTER (which a slug does not
#: require). A bare timeout number, a path or a paragraph of prose does not match.
_NAMEABLE_UTIL_RE = re.compile(r"^(?=[a-z0-9-]*[a-z])[a-z0-9][a-z0-9-]*$")

#: The shapes a problem line names a FIELD in (the validator's and the per-kind checker's).
#: Deliberately NOT a scan for any property-name word: a `kind: … is not one of [...]` line
#: carries the whole kind enum, several of which are also field names.
_FIELD_PATTERNS = (
    re.compile(r"'([a-z_][a-z0-9_]*)' is a required property"),
    re.compile(r"^([a-z_][a-z0-9_]*)(?:\.\d+)*:"),
    re.compile(r"'([a-z_][a-z0-9_]*)'(?: field)? is valid only together with"),
    re.compile(r"requires a non-empty '([a-z_][a-z0-9_]*)'"),
)

#: The rejection an UNPARSEABLE reply earns. It names no field, so the correction teaches the
#: contract's required fields instead.
_UNPARSEABLE = "reply did not contain a parseable JSON object"


def _described(field: str, cap: int = HELP_CHARS) -> str:
    """The contract's own first sentence about one field, at most `cap` characters — "" when it
    carries none (`kind` is a bare enum).
    """
    prop = ACTION_SCHEMA.get("properties", {}).get(field)
    text = str((prop or {}).get("description") or "").strip()
    head = text.split(". ")[0].rstrip(".")
    return head if len(head) <= cap else head[: cap - 1].rstrip() + "…"


def could_be_util(name: str) -> bool:
    """Could `name` name a util at all? A value that cannot is a field shift: never counted in
    per-util telemetry, and named by `field_shift_diagnosis`.
    """
    return bool(_NAMEABLE_UTIL_RE.match(name))


def util_rejection_outcome(obj: dict, allowed_kinds: set[str] | None = None,
                           grants: GrantPolicy | None = None) -> tuple[str, str] | None:
    """`(util name, "denied" | "rejected")` for a REJECTED util action, or None when the
    rejection is not attributable to a util — what per-util telemetry counts.

    "denied" is a permission refusal (a reserved util switched off, the util kind excluded by
    the workflow's `tools:`); "rejected" is a malformed call. A refused call never reaches the
    executor, so the validation seam is the one place to count it. The catalog pseudo-utils are
    discovery, not execution, and a `name` that could not be a util is a field shift: counting
    either would write a phantom util into the durable usage stream.
    """
    name = str(obj.get("name") or "").strip()
    if obj.get("kind") != "util" or not name or name in PSEUDO_UTILS:
        return None
    if not could_be_util(name):
        return None
    denied = ((allowed_kinds is not None and "util" not in allowed_kinds)
              or (grants is not None and _gate_refuses(grants, obj)))
    return name, ("denied" if denied else "rejected")


def _gate_refuses(grants: GrantPolicy, obj: dict) -> bool:
    """Whether the capability gate refuses this call. The gate judges schema-valid actions, and
    this is asked of a REJECTED one: a call too malformed for it to read is a malformed call,
    and counting it must never be what ends the turn.
    """
    try:
        return grants.deny(obj) is not None
    except Exception:
        return False


def field_shift_diagnosis(obj: dict) -> str:
    """Name a whole-object FIELD SHIFT — values sliding one key over — which the validator
    reports only as whichever field happened to carry a constraint: the symptom, not the fault.

    The signature is a `kind: "util"` whose `name` could not be a util name.
    """
    if str(obj.get("kind") or "") != "util":
        return ""
    name = str(obj.get("name") or "").strip()
    if not name or could_be_util(name):
        return ""
    shown = name if len(name) <= 80 else name[:77] + "…"
    return (f"LOOK AT THE WHOLE OBJECT, not only the field named above: `name` holds "
            f"{shown!r}, which cannot be a util name (utils are kebab-case and contain a "
            f"letter). That is the signature of a FIELD SHIFT — your values are one key out "
            f"of place, and most of the object is still schema-valid, so the problem listed "
            f"above is a symptom rather than the fault. Rebuild the action from scratch: "
            f"`name` is the util's name, `args` is a list of strings, `timeout_s` is a number "
            f"of seconds. Do not patch the one field you were told about.")


def _catalog_home(loop: Any) -> Path | None:
    """The library home whose `utils/` is this instance's real util catalog, or None: the loop
    is optional, and a rejection must never raise.
    """
    try:
        return Path(loop.ctx.server.libraries_home)
    except Exception:
        return None


def unkind_diagnosis(obj: dict, loop: Any = None) -> str:
    """What a `kind` that is NOT a kind really was: a FIELD used as a kind (`kind: "note"` — the
    intent was a rider, not an action) or a UTIL used as a kind (`kind: "page-fetch"` — the
    shape is `kind="util", name=…`).

    The util reading asks the instance's own catalog first and falls back to the hyphen rule —
    no action kind contains a hyphen — only for a name no util carries. A word that is both a
    real kind and a field name is never diagnosed. Disjoint from the other two diagnoses: a
    retired kind is in `retiredkinds.RETIRED`, and a field shift requires `kind == "util"`.
    """
    kind = str(obj.get("kind") or "").strip()
    if not kind or kind in KINDS:
        return ""
    if kind in ACTION_SCHEMA.get("properties", {}):
        quoted = _described(kind, UNKIND_HELP_CHARS)
        said = f' The contract says of it: "{quoted}".' if quoted else ""
        return (f"`{kind}` IS A FIELD, NOT A KIND. It is a property an action CARRIES, so it "
                f"belongs beside `kind`, never in it.{said} Re-send the action whose kind is "
                f"the thing you are actually doing, with `{kind}` as one of its fields.")
    if could_be_util(kind):
        if (home := _catalog_home(loop)) is not None and library.exists(home, kind):
            return (f"`{kind}` IS A UTIL, NOT A KIND — it is in this instance's catalog. "
                    f'To run it: kind="util", name="{kind}", args=[…]. '
                    f'`util name=list args=["{kind}"]` shows its exact usage first.')
        if "-" in kind:
            return (f"`{kind}` LOOKS LIKE A UTIL, NOT A KIND — no action kind contains a "
                    f'hyphen. To run it: kind="util", name="{kind}", args=[…]. If no util of '
                    f'that name exists, `util name=list args=["{kind}"]` shows its usage, or '
                    f"`util name=search` finds one by need.")
    return ""


def _fields_named(problems: Sequence[str]) -> list[str]:
    """The fields these problem lines are ABOUT, in the order they first appear."""
    found: list[str] = []
    for problem in problems:
        line = str(problem).strip()
        for pattern in _FIELD_PATTERNS:
            if (hit := pattern.search(line)) and hit.group(1) not in found:
                if hit.group(1) in ACTION_SCHEMA.get("properties", {}):
                    found.append(hit.group(1))
                break
    return found


def field_help(problems: Sequence[str]) -> str:
    """What the fields these problem lines name ARE, in the contract's own words — "" when
    nothing can be said. An unparseable reply names none, so it is told the required fields.
    """
    if any(_UNPARSEABLE in str(p) for p in problems):
        required = [f for f in ACTION_SCHEMA.get("required", []) if _described(f)]
        if not required:
            return ""
        lines = "\n".join(f"- `{f}`: {_described(f)}" for f in required)
        return ("An action is ONE JSON object. Every action needs these fields, whatever its "
                f"kind:\n{lines}")
    helps = [(f, d) for f in _fields_named(problems)[:MAX_FIELDS] if (d := _described(f))]
    if not helps:
        return ""
    lines = "\n".join(f"- `{f}`: {d}" for f, d in helps)
    plural = len(helps) > 1
    head = f"What the field{'s' if plural else ''} above {'are' if plural else 'is'} for:"
    return f"{head}\n{lines}"
