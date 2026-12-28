"""A routine's own config (`routine.yaml`): `RoutineConfig`, its loader, and the one writer of
grant decisions.

What the file says is the whole of the routine's config — nothing is layered under it. The
loader recovers per key: an unusable value is reported and reads as its default. Two refuse that
fallback: an enabled run gate, because a gate on defaults admits every fire, and `isolation`,
because its default is the weaker one. No run and no engine code writes this file;
`record_grants` records a person's decision.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, cast, get_args

import yaml
from pydantic import AliasPath, Field, ValidationError, ValidationInfo, field_validator

from rsched.connections.providers import PROVIDERS
from rsched.core.ids import is_slug
from rsched.core.paths import atomic_write_yaml, read_yaml

from .base import (
    DEFAULT_BUDGETS,
    DEFAULT_CAPABILITIES,
    DEFAULT_DELIBERATION,
    DEFAULT_ISOLATION,
    DEFAULT_LADDER,
    DEFAULT_PERMISSIONS,
    DEFAULT_ROOT_CHECK,
    DEFAULT_RULES,
    EFFORT_LEVELS,
    LADDER_KEYS,
    MODEL_KINDS,
    ROUTINE_MODEL_ROLES,
    UNCENSORED_OFF,
    Isolation,
    RootCheck,
)
from .lenient import (
    BareOff,
    BlankableStr,
    ConfigModel,
    HomePath,
    problem_lines,
    validate_lenient,
)
from .outcome import OutcomeConfig
from .rungate import RunGateConfig
from .timezone import default_tz, known_tz
from .tuning import load_tuning


class RoutineConfig(ConfigModel):
    """One routine's `routine.yaml`: when it runs, on which models, within which budgets,
    holding which permissions, rules, roots and bindings. Conversations and detached
    background tasks are routine-shaped dirs and load through it too. The recipe lives beside
    it as `main.md` + `stages/`.
    """

    slug: str
    dir: Path
    name: BlankableStr = ""
    # THE off switch, and its one spelling: `enabled: false` starts no run at all — no cron,
    # trigger, lane or one-shot fire and no manual start.
    enabled: bool = True
    run_gate: RunGateConfig = Field(default_factory=RunGateConfig)
    tags: list[str] = Field(default_factory=list)  # freeform, for filtering (e.g. "meta")
    cron: BlankableStr = Field("", validation_alias=AliasPath("schedule", "cron"))
    # no zone named = the server's, the zone the console shows and saves in
    tz: str = Field(default_factory=default_tz, validation_alias=AliasPath("schedule", "tz"))
    # "generated-from" provenance only: the recipe itself is materialized into main.md
    workflow_slug: BlankableStr = Field("", validation_alias=AliasPath("workflow", "library_slug"))
    workflow_commit: BlankableStr = Field(
        "", validation_alias=AliasPath("workflow", "library_commit"))
    # Conversations only: the library playbook it was seeded from; empty for a fresh one.
    playbook_slug: BlankableStr = Field("", validation_alias=AliasPath("playbook", "slug"))
    # Detached background tasks only: the spawning conversation ({slug, dir}) the result is
    # delivered back to.
    owner: dict | None = None
    # Branch conversations only: the conversation this one was forked from ({slug, turn,
    # forked}), and the whole fork chain, oldest first ([{slug, turn}, …]).
    parent: dict | None = None
    lineage: list | None = None
    description: BlankableStr = ""  # one-line human summary shown in the UI
    kind: BlankableStr = ""  # what this dir IS when not a routine: "conversation"
    # Role → catalog model NAME (`base.ROUTINE_MODEL_ROLES`), resolved live, so editing a
    # catalog model reaches every namer. An unset role takes the instance's default;
    # `supervisor` resolves through `main` while unset.
    models: dict[str, str] = Field(default_factory=dict)
    # Chat role → reasoning effort (`base.EFFORT_LEVELS`). A role with no entry runs at the
    # provider's default; whichever model of the role's failover chain serves a turn runs at
    # this effort.
    efforts: dict[str, str] = Field(default_factory=dict)
    # What the routine exists to produce, as numbers its scripts/outcome.py computes each
    # run. None = undeclared.
    outcome: OutcomeConfig | None = None
    # OAuth connection bindings: provider id → account label. The binding IS the grant: a
    # bound run gets that provider's access token injected into any util declaring it.
    connections: dict[str, str] = Field(default_factory=dict)
    # Remote-machine bindings: catalog machine NAMES this routine may act on. The list IS
    # the grant.
    machines: list[str] = Field(default_factory=list)
    # while a bound machine logs in as root: which calls are risk-rated first
    root_check: Annotated[RootCheck, BareOff] = DEFAULT_ROOT_CHECK
    # Where its commands run. The one key whose unusable value fails the load: read as the
    # default, a misspelled `vm` would run in the weaker jail.
    isolation: Isolation = DEFAULT_ISOLATION
    # Grant-decision rows (permissions/entities.py ids): deny-forever tombstones for any
    # entity, plus secret exposure, the one class with no native switch (absent = undecided,
    # asked on first use). Written only by the web layer recording a person's decision.
    grants: dict[str, bool] = Field(default_factory=dict)
    budgets: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_BUDGETS))
    # The two permission layers: `permissions` names the held CONDUCT docs (library prose in
    # the prompt); `capabilities` is the engine-enforced surface the run policy is loaded from
    # (permissions/grantpolicy.py). An explicit value wins; a silent file holds the defaults.
    permissions: list[str] = Field(default_factory=lambda: list(DEFAULT_PERMISSIONS))
    # The general rules this routine practises: library slugs, never copies.
    rules: list[str] = Field(default_factory=lambda: list(DEFAULT_RULES))
    # The library settings PATTERN this routine follows (docs/patterns.md): a reference the
    # page reads these values against, never a layer — nothing here is resolved from it.
    pattern: str = ""
    # The library's SHARED reminders this routine reads, by id. Its own local reminders need
    # no list.
    shared_reminders: list[str] = Field(default_factory=list)
    capabilities: dict = Field(default_factory=lambda: {
        k: list(v) if isinstance(v, list) else v for k, v in DEFAULT_CAPABILITIES.items()})
    fs_read_roots: list[HomePath] = Field(default_factory=list)
    # A write root directly under `.control/group-stores/` is a SHARED STORE, shared with
    # every other routine naming it (rsched/fleet/sharedstores.py).
    fs_write_roots: list[HomePath] = Field(default_factory=list)
    # Event triggers — fire the routine on an external event, alongside cron: one list of
    # {id, type, …} entries (scheduling/triggers.py, docs/triggers.md).
    triggers: list[dict] = Field(default_factory=list)
    # Retention deletes every run past this many after each run: 0 would delete them all.
    keep_runs: int = Field(30, ge=1, validation_alias=AliasPath("retention", "keep_runs"))
    # whether the routine-improver meta routine visits this routine
    improve: bool = True
    # Action chaining (engine/actions/chain.py): a reply's actions run in order within one
    # turn. On when the key is absent, and nothing writes the key but a user turning it off.
    chain_actions: bool = True
    # Live artifacts: whether a run is TAUGHT the form. Rendering is unconditional.
    charts: bool = False
    # The escalation ladder's user half (`base.DEFAULT_LADDER`): authority over being
    # watched is not machine-tunable, so it is here and not in tuning.yaml.
    ladder: dict = Field(default_factory=lambda: dict(DEFAULT_LADDER))
    # RUNTIME_FIELDS the loader fills from tuning.yaml: the deliberation level, and the whole
    # file as loaded.
    deliberation: str = DEFAULT_DELIBERATION
    tuning: dict = Field(default_factory=dict)

    @field_validator("cron")
    @classmethod
    def _croniter_accepts(cls, v: str) -> str:
        if v:
            from croniter import croniter  # deferred: only a scheduled routine pays for it

            try:
                croniter(v)
            except (ValueError, KeyError) as exc:
                raise ValueError(str(exc)) from exc
        return v

    _tz_known = field_validator("tz")(known_tz)

    @field_validator("description")
    @classmethod
    def _stripped(cls, v: str) -> str:
        return v.strip()

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, v: object) -> object:
        if v is None:
            return []
        return [str(t).strip() for t in v if str(t).strip()] if isinstance(v, list) else v

    @classmethod
    def _default_of(cls, field: str | None) -> object:
        """A field's own default — what an absent or unusable value reads as."""
        factory = cast("Callable[[], object]", cls.model_fields[str(field)].default_factory)
        return factory()

    @field_validator("fs_read_roots", "fs_write_roots", "models", "connections", "triggers",
                     "machines", mode="before")
    @classmethod
    def _none_as_absent(cls, v: object, info: ValidationInfo) -> object:
        # a bare `key:` (YAML null) reads as the field's own empty default
        return cls._default_of(info.field_name) if v is None else v

    @field_validator("models", mode="before")
    @classmethod
    def _bare_off_declines_the_referral(cls, v: object) -> object:
        # a bare `uncensored: off` is YAML's false; dropped, the role would take the instance
        # default and refer what the routine said it must not
        return ({**v, "uncensored": UNCENSORED_OFF}
                if isinstance(v, dict) and v.get("uncensored") is False else v)

    @field_validator("budgets", mode="before")
    @classmethod
    def _merged_over_defaults(cls, v: object) -> object:
        return {**DEFAULT_BUDGETS, **v} if isinstance(v, dict) else v

    @field_validator("permissions", "rules", mode="before")
    @classmethod
    def _default_unless_list(cls, v: object, info: ValidationInfo) -> object:
        # an explicit list wins ([] = holds none); absent or garbage reads as the defaults
        return [str(f) for f in v] if isinstance(v, list) else cls._default_of(info.field_name)

    @field_validator("capabilities", "ladder", mode="before")
    @classmethod
    def _default_unless_mapping(cls, v: object, info: ValidationInfo) -> object:
        # an explicit mapping wins ({} capabilities = everything gated off; a ladder block is
        # merged over its defaults by the loader); anything else reads as the defaults, which
        # for the ladder is OFF
        return v if isinstance(v, dict) else cls._default_of(info.field_name)


SCHEDULE_KEYS = frozenset({"cron", "tz"})
#: Fields the LOADER fills — the routine's own dir, and tuning.yaml's level and content — so
#: never routine.yaml keys: one found there is flagged unknown.
RUNTIME_FIELDS = frozenset({"dir", "deliberation", "tuning"})
#: Every top-level routine.yaml key: an aliased field loads from its CONTAINER key
#: (schedule.cron, workflow.library_slug, playbook.slug, retention.keep_runs).
TOP_KEYS = frozenset((set(RoutineConfig.model_fields) - RUNTIME_FIELDS - {
    "cron", "tz", "workflow_slug", "workflow_commit", "playbook_slug", "keep_runs"})
    | {"schedule", "workflow", "playbook", "retention"})
_RETIRED_SCHEDULE_KEYS = {
    "disabled": "a routine is switched off by the top-level `enabled: false`",
    "catchup": "catch-up was removed: a missed fire is skipped, whatever the cause",
}


def record_grants(routine_dir: Path, updates: dict[str, bool]) -> None:
    """Merge grant-decision rows (entity id → bool) into routine.yaml's `grants:` mapping.
    Called only by the web layer recording an explicit user decision; a run's one-time grants
    live in memory and never reach this file.
    """
    path = routine_dir / "routine.yaml"
    raw = read_yaml(path, {})
    if not isinstance(raw, dict):
        raise TypeError(f"{path}: expected a mapping at top level")
    grants = raw.get("grants")
    grants = dict(grants) if isinstance(grants, dict) else {}
    grants.update({str(k): bool(v) for k, v in updates.items()})
    raw["grants"] = grants
    atomic_write_yaml(path, raw)


def _key_problems(raw: dict, slug: str, routine_dir: Path) -> list[str]:
    """What is wrong with the file's own keys: the slug, the schedule's shape, and every key
    nothing reads — a misspelled key would otherwise revert to its default unseen.
    """
    problems: list[str] = []
    if not is_slug(slug):
        problems.append(f"slug {slug!r} is not kebab-case")
    if slug != routine_dir.name:
        problems.append(f"slug {slug!r} does not match directory name {routine_dir.name!r}")
    if not isinstance(raw.get("schedule") or {}, dict):
        problems.append("schedule: expected a mapping")
    problems.extend(f"{key}: unknown routine.yaml key — " + ("the loader fills it, never this file"
                    if key in RUNTIME_FIELDS else "check the spelling") + " (ignored)"
                    for key in sorted(set(raw) - TOP_KEYS))
    schedule_raw = raw.get("schedule")
    if isinstance(schedule_raw, dict):
        problems.extend(
            f"schedule.{key}: unknown routine.yaml key — "
            + _RETIRED_SCHEDULE_KEYS.get(key, "check the spelling") + " (ignored)"
            for key in sorted(set(schedule_raw) - SCHEDULE_KEYS))
    return problems


def _isolation_problem(raw: dict) -> str:
    """Why the file's `isolation` cannot be read, or "" — an absent key is the default."""
    modes = get_args(Isolation)
    value = raw.get("isolation", DEFAULT_ISOLATION)
    if value in modes:
        return ""
    return (f"isolation: {value!r} — expected one of {', '.join(modes)}; the routine does not "
            "load, because where its commands run is never guessed")


def _scrub_models(cfg: RoutineConfig) -> list[str]:
    """Model roles the engine does not know, and efforts that are not a level of a chat role."""
    problems = []
    for kind in [k for k in cfg.models if k not in ROUTINE_MODEL_ROLES]:
        hint = (" — the subroutine role is retired: children run the routine's MAIN model "
                "by default (a call overrides per child); remove this key"
                if kind == "subroutine" else "")
        problems.append(f"models.{kind}: unknown model kind "
                        f"(expected one of {ROUTINE_MODEL_ROLES}){hint}")
        del cfg.models[kind]
    for role, level in [(r, v) for r, v in cfg.efforts.items()
                        if r not in MODEL_KINDS or v not in EFFORT_LEVELS]:
        problems.append(f"efforts.{role}: {level!r} — expected a chat role "
                        f"({', '.join(MODEL_KINDS)}) set to one of "
                        f"{', '.join(EFFORT_LEVELS)} (ignored)")
        del cfg.efforts[role]
    return problems


def _scrub_ladder(cfg: RoutineConfig) -> list[str]:
    """The ladder block: unknown keys dropped, defaults filled in, two values type-checked."""
    problems = []
    for key in [k for k in cfg.ladder if k not in LADDER_KEYS]:
        problems.append(f"ladder.{key}: unknown ladder key (expected one of "
                        f"{sorted(LADDER_KEYS)})")
        del cfg.ladder[key]
    cfg.ladder = {**DEFAULT_LADDER, **cfg.ladder}
    if not isinstance(cfg.ladder["enabled"], bool):
        problems.append(f"ladder.enabled: expected true or false, got "
                        f"{cfg.ladder['enabled']!r} (ignored)")
        cfg.ladder["enabled"] = DEFAULT_LADDER["enabled"]
    height = cfg.ladder["rung_height"]
    if not (isinstance(height, int) and not isinstance(height, bool) and height > 0):
        problems.append(f"ladder.rung_height: expected a whole number above zero, got "
                        f"{height!r} (ignored)")
        cfg.ladder["rung_height"] = DEFAULT_LADDER["rung_height"]
    return problems


def scrub_bindings(cfg: RoutineConfig, raw: dict) -> list[str]:
    """Judge what the loaded mappings name — model roles, efforts, connections, budgets, the
    ladder — against their vocabularies: every unusable entry is removed from `cfg` and
    returned as a problem line, so a run starts on the default instead of on a guess.
    """
    problems = _scrub_models(cfg)
    for prov in [p for p in cfg.connections if p not in PROVIDERS]:
        problems.append(
            f"connections.{prov}: unknown provider (expected one of {sorted(PROVIDERS)})")
        del cfg.connections[prov]
    for key in [k for k in cfg.budgets if k not in DEFAULT_BUDGETS]:
        problems.append(f"budgets.{key}: unknown budget")
        del cfg.budgets[key]
    if "deliberation" in raw:
        problems.append("deliberation: belongs in tuning.yaml (machine-tunable behavior) "
                        "— the routine.yaml key is ignored")
    return problems + _scrub_ladder(cfg)


def _normalize_owned_above(cfg: RoutineConfig) -> list[str]:
    """Normalize the blocks whose vocabulary a higher package owns — capabilities, grant
    rows, triggers — in place, and report a credential store named as a folder root.
    """
    # deferred: permissions and scheduling sit above config (they read these very models)
    from rsched.permissions.capabilities import normalize_capabilities
    from rsched.permissions.entities import normalize_grants
    from rsched.permissions.fsroots import GUARDED_ROOT_REASON, roots_naming_a_store
    from rsched.scheduling.triggers import validate_triggers

    cfg.capabilities, problems = normalize_capabilities(cfg.capabilities)
    cfg.grants, grant_problems = normalize_grants(cfg.grants)
    problems += grant_problems
    # REPORTED, never dropped: a routine whose job is auditing the server's own configuration
    # holds such a root on purpose, and one vanishing from under its next run fails it with
    # nothing naming the cause. The PATCH edges refuse a NEW one.
    for key in ("fs_read_roots", "fs_write_roots"):
        problems.extend(f"{key}: {root} {GUARDED_ROOT_REASON}. Every run of this routine "
                        "has it mounted — narrow the grant to what the recipe needs."
                        for root in roots_naming_a_store(getattr(cfg, key)))
    cfg.triggers, trigger_problems = validate_triggers(cfg.triggers)
    return problems + trigger_problems


def load_routine(routine_dir: Path) -> tuple[RoutineConfig | None, list[str]]:
    """(config, problems) for <dir>/routine.yaml. None when the file cannot be read as a
    mapping, when its run gate or its isolation is invalid, or when per-key recovery gave up
    under an enabled gate; every other problem is recovered from and reported.
    """
    path = routine_dir / "routine.yaml"
    try:
        raw = read_yaml(path, {})
    except OSError as exc:
        return None, [f"{path}: {exc}"]
    except yaml.YAMLError as exc:
        return None, [f"{path}: invalid YAML: {exc}"]
    if not isinstance(raw, dict):
        return None, [f"{path}: expected a mapping at top level"]

    slug = str(raw.get("slug") or routine_dir.name)
    problems = _key_problems(raw, slug, routine_dir)
    try:
        gate = RunGateConfig.model_validate(raw.get("run_gate", {}))
    except ValidationError as exc:
        return None, [*problems, *problem_lines(exc, ("run_gate",))]
    if wrong := _isolation_problem(raw):
        return None, [*problems, wrong]
    cfg = validate_lenient(RoutineConfig, {**raw, "slug": slug, "dir": routine_dir}, problems)
    if cfg is None:
        if gate.enabled:
            return None, [*problems, "run_gate: enabled gate forbids whole-config fallback"]
        cfg = RoutineConfig(slug=slug, dir=routine_dir,
                            isolation=raw.get("isolation", DEFAULT_ISOLATION))
    cfg.run_gate = gate
    cfg.name = cfg.name or slug
    if not cfg.description:
        problems.append("description is empty — every routine needs a one-line "
                        "description (shown in the UI)")
    problems += scrub_bindings(cfg, raw)
    cfg.tuning, tuning_problems = load_tuning(routine_dir)
    cfg.deliberation = cfg.tuning.get("deliberation", DEFAULT_DELIBERATION)
    problems += tuning_problems
    problems += _normalize_owned_above(cfg)
    if not (routine_dir / "main.md").exists():
        problems.append("no main.md — the routine's recipe was not materialized in")
    return cfg, problems
