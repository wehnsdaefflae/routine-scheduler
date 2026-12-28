"""The `config_confirm` dial — which of a routine's OWN config changes need no decision.

A run never writes `routine.yaml`: it proposes a `config_patch` on an `ask_user`. The dial
says which proposals are applied without a decision card: `always` (the default) none,
`own_fields` a patch naming only the `OWN_FIELDS` allow-list, `never` any patch field that is
not sealed. The SEALED set is absolute — no dial value lets a run change its own authority
surface — and a patch is refused whole or applied whole. Pure policy: the apply enforces it,
never the asking run's restraint.
"""

from __future__ import annotations

from rsched.settings.configflow import ROUTINE_PATCH_FIELDS

#: The capabilities key, and its ladder least → most permissive. Its own ladder, not the
#: create-or-revise one the other approval dials share.
DIAL = "config_confirm"
LEVELS = ("always", "own_fields", "never")
DEFAULT_LEVEL = "always"

#: Never autonomous, whatever the dial says. Each line says why: a seal whose reason is
#: unrecorded is a seal a later change argues away.
SEALED: frozenset[str] = frozenset({
    "permissions",      # the held conduct docs: what the routine may reach at all
    "capabilities",     # the machine-enforced half of that same authority
    "fs_read_roots",    # what it may read — the sandbox jail
    "fs_write_roots",   # what it may write — likewise
    "models",           # a role naming an absent model takes the routine dark
    "grants",           # the decision rows: secret exposure and deny-forever tombstones
    "connections",      # OAuth account bindings — which account's data it reaches
    "machines",         # the SSH hosts it may act on
    "isolation",        # where its commands run: leaving the machine weakens its containment
    "root_check",       # it lifts the risk rating of the calls a root login makes
})

#: What `own_fields` applies: the knobs whose blast radius is the routine's own run and which
#: it can justify from its own measured behaviour. Deliberately absent: `schedule` and
#: `enabled` (a routine must not quietly stop running), `run_gate` (admission is the
#: operator's floor), `outcome` (marking its own homework), `improve`, `rules` and
#: `shared_reminders` (they reach other routines' surfaces), and the labels.
OWN_FIELDS: frozenset[str] = frozenset({
    "budgets",              # the runaway backstops
    "efforts",              # reasoning effort per role: a fixed vocabulary, a cost/quality knob
    "deliberation",         # the say contract's level
    "keep_runs",            # run retention
    "ladder_turn_interval",  # the escalation ladder's turn interval …
    "oversight_turns",      # … and a rung's turn cap
})


def level_of(caps: object) -> str:
    """The dial a capabilities mapping holds — `always` when it is absent or unrecognised, so
    a typo fails closed. The ONE reading, for the page that shows it and the apply alike.
    """
    value = (caps or {}).get(DIAL) if isinstance(caps, dict) else None
    return value if value in LEVELS else DEFAULT_LEVEL


def allowed_fields(level: str) -> frozenset[str]:
    """The patch fields this dial value applies autonomously for the routine's OWN config.
    `never` reaches every unsealed patch field — `schedule`, `outcome` and `enabled` included.
    """
    if level == "never":
        return frozenset(ROUTINE_PATCH_FIELDS) - SEALED
    if level == "own_fields":
        return OWN_FIELDS
    return frozenset()


def _sealed_keys(patch: dict) -> list[str]:
    """The patch's keys that touch the sealed surface, as the caller spelled them — a dotted
    `models.main` included, which a membership test on `models` would let past.
    """
    return sorted(k for k in patch if k in SEALED or str(k).split(".", 1)[0] in SEALED)


def refusals(patch: dict, level: str, *, cross_routine: bool = False) -> list[str]:
    """Why this patch may NOT be applied without a decision — empty when it may.

    ALL OR NOTHING, in the order the reasons outrank each other: a partial autonomous apply
    would settle the record as handled while dropping the half that needed the operator.
    """
    if not patch:
        return ["the config_patch names no field to apply."]
    if sealed := _sealed_keys(patch):
        return [(f"config_patch key(s) {', '.join(repr(k) for k in sealed)} are SEALED: no "
                 f"{DIAL} value lets a run change its own authority surface, role bindings or "
                 f"sandbox roots autonomously. This stays the operator's decision.")]
    if cross_routine:
        return [(f"the config_patch names another routine: a change to someone else's config "
                 f"is always the operator's decision, whatever this routine's {DIAL} says.")]
    if level not in ("own_fields", "never"):
        return [(f"{DIAL} is 'always' for this routine: every config change it proposes is the "
                 f"operator's decision.")]
    allowed = allowed_fields(level)
    if stray := sorted(k for k in patch if k not in allowed):
        return [(f"{DIAL} is {level!r} and config_patch key(s) "
                 f"{', '.join(repr(k) for k in stray)} are not autonomous at that level. "
                 f"Autonomous here: {', '.join(sorted(allowed)) or 'nothing'}.")]
    return []
