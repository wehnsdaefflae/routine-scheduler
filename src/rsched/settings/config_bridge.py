"""The CONFIG BRIDGE's filing check — what a `config_patch` riding a decision record is FOR, and
whether the apply that will carry it out would take it.

A run cannot write routine.yaml: it proposes the change on an `ask_user` and the Decisions page
applies it with one click. The checks run where the durable record is WRITTEN
(`interact.handle_ask`), never at apply time, so a record never reaches the operator wearing an
apply button that cannot work.

This file holds the KEY half — the target surface (`patch_target`), its fields (`patch_shape`,
`server_shape`) and mapping fields' inner keys (`patch_nested`). The VALUE half is
`config_values.py`. `resolve` composes both and is the one entry point.
"""

from __future__ import annotations

from pathlib import Path

from rsched.runs import runkind

# The VALUE half, re-exported: callers import it from this module.
from .config_values import (
    capability_removal,
    capability_value,
    grant_value,
    machine_value,
    model_value,
    outcome_value,
    role_value,
    schedule_value,
)

__all__ = ["capability_removal", "capability_value", "grant_value", "live_fields",
           "machine_value", "model_row_shape", "model_value", "outcome_value", "patch_nested",
           "patch_options", "patch_shape", "patch_target", "resolve", "role_value",
           "schedule_value", "server_shape", "standing_problem"]


def resolve(ctx, cpatch: dict | None, options: list[str] | None = None) -> tuple[str, str]:
    """`(target, error)` for the `config_patch` an ask carries: the OPTIONS first — a card whose
    rendered choices and executable payload can disagree is refused whatever its body says —
    then the target, which POPS the routing key, then the body, judged in the vocabulary of the
    surface that target means. `target` is "" for the asker itself; a non-empty `error` refuses
    the ask before any record exists.
    """
    conversation = runkind.lands_in_conversation(ctx)
    if error := patch_options(cpatch, options):
        return "", error
    target, error = patch_target(ctx, cpatch, conversation=conversation)
    return target, (error or standing_problem(ctx.server, cpatch, target,
                                              conversation=conversation)
                    or capability_value(ctx, cpatch, target)
                    or capability_removal(ctx, cpatch, target))


def standing_problem(server, cpatch: dict | None, target: str = "", *,
                     conversation: bool = False) -> str:
    """Why the apply would refuse this patch body, or "" — every filing check that needs only
    the SERVER, not the asking run, so the Decisions page re-asks it of a STORED patch
    (`web/decision_pickup.patches_unfit`): a record filed before a check existed, or a
    vocabulary that moved since, would otherwise keep a button that can only fail.
    """
    target_conv = conversation and not target
    return (patch_shape(cpatch, target, conversation=conversation)
            or patch_nested(cpatch) or outcome_value(cpatch)
            or schedule_value(cpatch) or grant_value(cpatch)
            or role_value(server, cpatch) or machine_value(server, cpatch)
            or model_value(cpatch, conversation=target_conv))


def patch_options(patch: dict | None, options: list[str] | None) -> str:
    """Refuse ONE patch offered beside SEVERAL options — the card whose rendered choices and
    whose executable payload can describe different outcomes.

    The apply path carries out the PAYLOAD while the stored answer records the OPTION, and
    nothing compares them, so picking any choice applies the one body the ask attached. Measured
    on a three-option card recommending a metered model: the operator picked a different option
    in the words "and not metered", the answer came back reading `config_patch APPLIED`, and what
    went live was the recommendation he had just rejected. He cannot see the discrepancy — the
    option he clicked said one thing and the file says another — which is why this is refused at
    ask time rather than softened at apply time (operator's ruling: at most ONE option, whose
    text restates its own payload).

    An ask carrying NO options is the ordinary apply card and is untouched; so is a
    multi-option ask carrying no patch. Only the COMBINATION is the dishonest shape.
    """
    if not patch or len(options or []) <= 1:
        return ""
    return (f"an ask_user carrying a `config_patch` may offer at most ONE option, and this one "
            f"offers {len(options or [])}. The apply would carry out the PATCH whichever option "
            f"is picked, while the answer records the option — so the card can tell the user one "
            f"thing and do another, and he cannot see the difference. Either file ONE option "
            f"whose text restates this patch's own payload, or drop the `config_patch` and ask "
            f"the choice as prose, then file the apply card for the answer he gives.")


def live_fields(ctx, cpatch: dict | None, target: str = "") -> dict:
    """What a LIVE blocking question must carry so the surface the operator is READING can
    offer the patch's one apply control — or `{}` when the ask carries no patch.

    Everything rendered while the run WAITS (the pinned panels and the Decisions page's live
    row) is built from the status.json copy, not the durable record, so a patch missing here
    reaches no surface. The fields are what `static/components/configproposal.js` routes on:
    the PATCH body, the resolved target (absent = the asker) and the home. Absent for an
    ordinary ask.
    """
    if not cpatch:
        return {}
    return {"config_patch": cpatch, "routine": ctx.routine.slug,
            **({"config_target": target} if target else {}),
            **({"conversation": True} if runkind.lands_in_conversation(ctx) else {})}


def patch_shape(patch: dict | None, target: str = "", *, conversation: bool = False) -> str:
    """Refuse a `config_patch` whose KEYS the apply route would reject, at the moment it is
    filed rather than when the operator clicks.

    The keys are judged in the vocabulary of the surface the apply will PATCH — `RoutinePatch`
    or, for a conversation's proposal about itself, `ConversationPatch` — never their union.
    `configflow` spells both sets out and `tests/test_configflow.py` pins them to the models.
    An empty patch is left to the caller.
    """
    if not patch:
        return ""
    from .configflow import (
        CONVERSATION_PATCH_FIELDS,
        MODEL_ROW_KEY,
        ROUTINE_PATCH_FIELDS,
        SERVER_KEY,
    )
    if SERVER_KEY in patch:
        return server_shape(patch, target)
    if MODEL_ROW_KEY in patch:
        return model_row_shape(patch, target)
    # `patch_target` already POPPED the routing key: the surface comes from the target
    if conversation and not target:
        # the asker's own conversation; a resolved routine target is judged as a routine
        known, surface = set(CONVERSATION_PATCH_FIELDS), "conversation config"
    else:
        known, surface = set(ROUTINE_PATCH_FIELDS) | {"routine"}, "routine config"
    stray = sorted(k for k in patch if k not in known)
    if not stray:
        return ""
    return (f"config_patch key(s) {', '.join(repr(k) for k in stray)} are not {surface} — the "
            f"apply would refuse them and the user would be left with a decision he can read "
            f"and not take. The body IS the PATCH body, so filesystem roots are "
            f"`fs_read_roots` and `fs_write_roots` (flat lists of paths), not a nested object. "
            f"Valid keys here: {', '.join(sorted(known))}.")


#: What a stray inner key COSTS, said per field because the two fates differ and the difference
#: is the whole of F1019: a bad `budgets`/`models`/`efforts` key is refused by the apply, so the
#: operator reads a decision he cannot take; a bad `capabilities` key is FLOORED AWAY while the
#: apply reports success, so he reads a decision he already took and that did nothing.
_REFUSED = ("The apply would refuse the whole patch and the user would be left with a decision "
            "he can read and not take.")
_FLOORED = ("The apply would report SUCCESS and write the mapping without it, so the grant "
            "would silently not happen — worse than a refusal, because nothing says so. A "
            "capability is granted by the PERMISSION that requires it: carry it as a top-level "
            '`"permissions": [...]` entry (`util-authoring` covers write_util/revise_util), '
            "and use `capabilities` only for its own settings.")


def patch_nested(patch: dict | None) -> str:
    """Refuse a mapping field whose INNER keys the apply would reject — the same dead button
    one level down.

    Judged against the closed vocabularies in `config/base.py` (`DEFAULT_BUDGETS`,
    `ROUTINE_MODEL_ROLES`, `MODEL_KINDS`, `EFFORT_LEVELS`), the same for both patch surfaces. A
    VALUE needing server state stays with the click: a filing check stricter than the apply
    would refuse a proposal that works.
    """
    if not patch:
        return ""
    from rsched.config.base import (
        DEFAULT_BUDGETS,
        EFFORT_LEVELS,
        MODEL_KINDS,
        ROUTINE_MODEL_ROLES,
    )
    from rsched.permissions.capabilities import SETTING_DEFAULTS

    # The vocabulary the APPLY keeps, read from the loader every routine goes through
    # (`capabilities.normalize_capabilities`) rather than restated here. `DEFAULT_CAPABILITIES` is
    # what a routine with NO block of its own means — five keys — and judging a patch against
    # it refused four settings the apply accepts (`rule_confirm`, `remind_confirm`,
    # `config_confirm`, `jobs`, carried by 33/33/23/23 of the fleet's routine.yaml files),
    # which is exactly the "filing check stricter than the apply" this function's own contract
    # forbids. One definition, so the two cannot disagree again.
    capability_keys = ("actions", "utils", *SETTING_DEFAULTS)

    for field, known, noun, fate in (
            ("budgets", tuple(DEFAULT_BUDGETS), "budget", _REFUSED),
            ("models", ROUTINE_MODEL_ROLES, "model", _REFUSED),
            ("efforts", MODEL_KINDS, "effort", _REFUSED),
                         # F1019: `capabilities` was the one mapping field whose inner keys
                         # nothing judged. `capability_value` reads its `actions`/`utils` LISTS
                         # and a patch that carries neither reaches it as an empty question, so
                         # grant-hunter's `{"capabilities": {"write_util": true}}` was filed,
                         # offered, approved — and floored away to nothing while the apply
                         # reported success. The grant's real spelling is a `permissions:` entry
                         # (`util-authoring`), one surface up. That row then read
                         # `config_patch_applied: false`: literally true, operationally
                         # misleading, and 2 of 5 spot-checked `false` rows were this.
            ("capabilities", capability_keys, "capability setting", _FLOORED)):
        value = patch.get(field)
        if not isinstance(value, dict):
            continue
        if stray := sorted(k for k in value if k not in known):
            return (f"config_patch {field}: {', '.join(repr(k) for k in stray)} "
                    f"{'is' if len(stray) == 1 else 'are'} not a {noun} this instance has "
                    f"— expected one of {', '.join(known)}. {fate}")
    levels = patch.get("efforts")
    if isinstance(levels, dict) and (bad := sorted(
            f"{role}={level!r}" for role, level in levels.items()
            if level not in ("", None) and level not in EFFORT_LEVELS)):
        return (f"config_patch efforts: {', '.join(bad)} — a reasoning effort is one of "
                f"{', '.join(EFFORT_LEVELS)}, or null for the provider's own default.")
    return ""


def server_shape(patch: dict, target: str = "") -> str:
    """Refuse a `{"server": {...}}` patch (the INSTANCE surface) the apply route would reject.

    Refused: a body mixing `server` with routine keys (one patch, one route — a mixed body
    would half-land); a `server` value that is not a non-empty mapping; a key outside the
    `SERVER_PATCH_FIELDS` ALLOW-LIST. The apply route enforces the allow-list AGAIN — that is
    the boundary; this only makes the refusal arrive on the filing turn.
    """
    from .configflow import SERVER_KEY, SERVER_PATCH_FIELDS

    if target:
        return (f"config_patch names routine {target!r} AND the {SERVER_KEY!r} surface: the "
                f"instance config is nobody's routine. Drop `routine` to propose a server "
                f"change, or drop `{SERVER_KEY}` to propose a routine change.")
    if elsewhere := sorted(k for k in patch if k != SERVER_KEY):
        return (f"config_patch mixes the {SERVER_KEY!r} surface with "
                f"{', '.join(repr(k) for k in elsewhere)}: one patch is applied by ONE route, "
                f"so a mixed body would half-land. File the server change and the routine "
                f"change as two decisions.")
    body = patch[SERVER_KEY]
    if not isinstance(body, dict):
        return (f"config_patch {SERVER_KEY!r} must be an object of instance config fields, "
                f'e.g. {{"{SERVER_KEY}": {{"decision_model": "jev"}}}}.')
    if not body:
        return (f"config_patch {SERVER_KEY!r} is empty: it names no field to apply. "
                f"Patchable here: {', '.join(sorted(SERVER_PATCH_FIELDS))}.")
    if stray := sorted(k for k in body if k not in SERVER_PATCH_FIELDS):
        return (f"config_patch {SERVER_KEY} key(s) {', '.join(repr(k) for k in stray)} are not "
                f"patchable instance config — the apply would refuse them and the user would "
                f"be left with a decision he can read and not take. The catalogs "
                f"(`endpoints`, `models`, `machines`, `decision_endpoints`, `decision_models`) "
                f"have their own settings routes, and the auth tokens, bind address and homes "
                f"are install-time. Patchable here: "
                f"{', '.join(sorted(SERVER_PATCH_FIELDS))}.")
    return ""


def model_row_shape(patch: dict, target: str = "") -> str:
    """Refuse a `{"model_row": {...}}` patch (ONE CATALOG ROW) the apply route would reject.

    Same shape of refusal as `server_shape`, plus the one thing a row patch has that an
    instance patch does not: it must say WHICH row. The apply enforces the allow-list again —
    that is the boundary; this only makes the refusal arrive on the filing turn.
    """
    from .configflow import MODEL_ROW_KEY, MODEL_ROW_PATCH_FIELDS

    patchable = ", ".join(sorted(MODEL_ROW_PATCH_FIELDS))
    if target:
        return (f"config_patch names routine {target!r} AND the {MODEL_ROW_KEY!r} surface: a "
                f"model catalog row is nobody's routine. Drop `routine` to propose a catalog "
                f"change, or drop `{MODEL_ROW_KEY}` to propose a routine change.")
    if elsewhere := sorted(k for k in patch if k != MODEL_ROW_KEY):
        return (f"config_patch mixes the {MODEL_ROW_KEY!r} surface with "
                f"{', '.join(repr(k) for k in elsewhere)}: one patch is applied by ONE route, "
                f"so a mixed body would half-land. File them as two decisions.")
    body = patch[MODEL_ROW_KEY]
    if not isinstance(body, dict):
        return (f"config_patch {MODEL_ROW_KEY!r} must be an object naming the row and the "
                f'field(s) to change, e.g. {{"{MODEL_ROW_KEY}": {{"name": "my-model", '
                f'"endpoint": "other-endpoint"}}}}.')
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        return (f"config_patch {MODEL_ROW_KEY!r} needs a `name`: this surface changes ONE "
                f"EXISTING catalog row, so the row it means has to be named. Patchable "
                f"fields: {patchable}.")
    if not (fields := {k: v for k, v in body.items() if k != "name"}):
        return (f"config_patch {MODEL_ROW_KEY!r} names row {name!r} and no field to change. "
                f"Patchable here: {patchable}.")
    if stray := sorted(k for k in fields if k not in MODEL_ROW_PATCH_FIELDS):
        return (f"config_patch {MODEL_ROW_KEY} key(s) {', '.join(repr(k) for k in stray)} are "
                f"not proposable on a catalog row — the apply would refuse them and the user "
                f"would be left with a decision he can read and not take. A row's `name` and "
                f"`model` IDENTIFY it and `fallbacks` is a routing chain, so changing one is "
                f"replacing the model rather than adjusting it; endpoints carry key material "
                f"and stay operator-only. Patchable here: {patchable}.")
    return ""


def patch_target(ctx, cpatch: dict | None, *, conversation: bool = False) -> tuple[str, str]:
    """What a `config_patch` is FOR — its own asker unless the patch names another routine.

    Returns `(target, error)`. `target` is `""` when the patch is for the asker itself.

    D123: the slug rides INSIDE the patch as `routine` (keeping `config_patch` one schema
    object) and is popped here so the rest is a clean PATCH body. An unknown slug is refused on
    the asking turn; falling back to the asker is never done. The target resolves against the
    ROUTINES home whoever asks; a `routine` naming the asker means the asker itself only when
    the asker IS a routine.
    """
    if not cpatch:
        return "", ""
    want = str(cpatch.pop("routine", "") or "").strip()
    if not want or (want == ctx.root_routine_dir.name and not conversation):
        return "", ""
    home = Path(ctx.server.routines_home)
    if not (home / want / "routine.yaml").exists():
        return "", (f"config_patch routine {want!r}: no such routine under {home} — the "
                    "target must name an installed routine by its slug, as the Routines "
                    "page lists it. Omit `routine` to propose the change for yourself.")
    return want, ""
