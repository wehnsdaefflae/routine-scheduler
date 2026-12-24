"""The grant-ENTITY grammar — one namespaced id, `<class>:<name>`, for everything a run can be
granted, so every access request, denial tombstone and one-run grant speaks the same language.

It spans the capability layer (gated action kinds, reserved utils and verbs, the run-history
and reminder settings), the resource layer (secrets, connections, machines, filesystem roots)
and the recreate unlock. Each entity has four decision states: allowed forever is its NATIVE
routine.yaml key (for `secret:`, which has none, a `grants:` true row), denied forever a
`grants:` false row, and allowed or denied now is run-scoped and in memory.
"""

from __future__ import annotations

from rsched.core.ids import is_slug
from rsched.core.paths import expand
from rsched.secrets.secrets import KEY_RE

from .capabilities import GATED_KINDS, REMINDER_LEVELS, RUN_HISTORY_LEVELS, is_util_entry

#: The entity classes. A name's SHAPE is judged here; whether the thing exists is judged at
#: request time, against the live vocabularies (`availability`).
CLASSES = ("action", "util", "secret", "connection", "machine",
           "fs-read", "fs-write", "runs", "reminders", "recreate")
#: Resource entities flow to child runs, which inherit their parent's resources; capability
#: entities are top-level only (a child runs with capabilities off).
RESOURCE_CLASSES = frozenset({"secret", "connection", "machine", "fs-read", "fs-write"})
#: Never offered "allow forever": a fresh user deletion must always outrank an old grant, so
#: recreating a deleted util is decided per run.
NO_FOREVER_CLASSES = frozenset({"recreate"})
#: Classes whose USE the engine sees as a turn action, so "allow once" is an exact promise:
#: the next matching action that dispatches spends it.
TURN_ACTION_CLASSES = frozenset({"action", "util", "runs"})
#: Every once-grantable class. A secret or an fs root is used inside a util subprocess the
#: engine never sees as a turn, so its "once" is the coarser promise: spent by the next
#: dispatched action that RECEIVES it. A connection or a machine is a binding no single action
#: uses up, and `recreate:` is a per-run unlock.
ONCE_CLASSES = TURN_ACTION_CLASSES | frozenset({"secret", "fs-read", "fs-write"})
#: `grants:` TRUE rows are legal only where no native routine.yaml switch exists.
TRUE_ROW_CLASSES = frozenset({"secret"})

#: The setting classes and the levels one can be asked for (the all-off value is not a grant).
_LEVELS = {"runs": RUN_HISTORY_LEVELS[1:], "reminders": REMINDER_LEVELS[1:]}


def parse_entity(eid: object) -> tuple[str, str] | None:
    """`(class, name)` for a well-shaped entity id, else None. An fs-* name comes back as an
    absolute expanded path, so the same directory always yields the same id.
    """
    if not isinstance(eid, str) or ":" not in eid:
        return None
    cls, _, name = eid.partition(":")
    name = name.strip()
    if cls not in CLASSES or not name:
        return None
    if cls == "util" and (not is_util_entry(name) or name.endswith(":")):
        return None
    if cls in ("recreate", "connection") and not is_slug(name):
        return None
    if cls == "action" and name not in GATED_KINDS:
        return None
    if cls == "secret" and not KEY_RE.match(name):
        return None
    if cls in _LEVELS and name not in _LEVELS[cls]:
        return None
    if cls.startswith("fs-"):
        name = str(expand(name))
    return cls, name


def is_resource(eid: str) -> bool:
    parsed = parse_entity(eid)
    return parsed is not None and parsed[0] in RESOURCE_CLASSES


def normalize_grants(raw: object) -> tuple[dict[str, bool], list[str]]:
    """Validate and canonicalize a routine.yaml `grants:` mapping (entity id → bool). An
    invalid row is dropped and reported: a bad edit degrades one row, never a run. A TRUE row
    is legal only for TRUE_ROW_CLASSES — anywhere else it would be a second authority beside
    the class's native config key.
    """
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        return {}, ["grants must be a mapping of entity id (class:name) → true/false"]
    out: dict[str, bool] = {}
    problems: list[str] = []
    for key, val in raw.items():
        parsed = parse_entity(key)
        if parsed is None:
            problems.append(f"grants: {key!r} is not an entity id "
                            f"(<class>:<name>, classes: {', '.join(CLASSES)})")
            continue
        if not isinstance(val, bool):
            problems.append(f"grants.{key}: must be true (allowed) or false (denied forever)")
            continue
        cls, name = parsed
        if val and cls not in TRUE_ROW_CLASSES:
            problems.append(f"grants.{key}: a true row is only valid for secret:* — "
                            f"'{cls}' grants live in their native routine.yaml key")
            continue
        out[f"{cls}:{name}"] = val
    return out, problems
