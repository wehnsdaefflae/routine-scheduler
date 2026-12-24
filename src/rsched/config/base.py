"""Shared config vocabulary: the default sets, type aliases, the lenient pydantic base,
and the degrade-per-key validator every loader uses. Split from the old single config.py;
the public surface is unchanged (config/__init__ re-exports everything).
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, BeforeValidator, ConfigDict, ValidationError

from rsched.core.paths import expand

DEFAULT_BUDGETS = {
    "max_turns": 60,
    # 0 = DERIVE (the default): a cumulative turn ceiling across ALL of a run's resume
    # windows, 3x max_turns (engine/turnwindow.TOTAL_TURN_MULTIPLE). max_turns bounds ONE
    # window — a resume re-bases it (engine/loop/boot.py), so a run that keeps resuming was
    # bounded by NOTHING while this was -1: four audited runs reached turn 348/276/423/416
    # against a max_turns of 200/200/400, each reporting ~180-380 "turns left" from its own
    # fresh window, and nothing said the two numbers measured different things (F564/D155).
    # An explicit value still wins, INCLUDING -1 = deliberately unlimited.
    "max_total_turns": 0,
    "max_wall_clock_min": 45,
    # -1 = unlimited: for max_total_tokens this is the default (every finite cap we tried,
    # 500k then 1.5M, eventually cut off legitimate work). max_wall_clock_min and max_cost
    # also honor -1 = unlimited, so an operator can lift the time, token, and dollar ceilings
    # independently and let max_turns be the sole backstop. Set a positive number to bound
    # spend on a specific routine. max_cost is a whole-dollar ceiling on NOTIONAL spend
    # (endpoints/usage.dollars_spent): `usage["notional"]`, which endpoints/catalog/prices.py stamps
    # on every completion whatever transport carried it, and which IS the provider's own billed
    # figure wherever one is reported. It used to read `usage["cost"]` alone — then written by one
    # adapter (OpenRouter) and by no `anthropic` endpoint — so the ceiling bounded nothing on the
    # route most routines inherit through system_model (F758). On a subscription route the cap
    # therefore bounds list-price dollars, not an invoice; -1 = no cap.
    "max_total_tokens": -1,
    "max_cost": -1,
    "max_child_runs": 8,
    "max_child_depth": 2,
    # 480 (8h) deployment norm: a 5-minute default seeded a blocking-ask timeout trap into
    # every new routine (recurred on scheduler-improvement-research + global-utils-review,
    # each hand-fixed). Raised deployment-wide per config-optimizer q-20260717-191914-24.
    "ask_timeout_min": 480,
}
# The two-layer permission defaults a new routine gets when routine.yaml is silent.
# PERMISSIONS are conduct docs (library prose reaching the prompt when held);
# CAPABILITIES are the atomic machine-enforced surface (see permissions/capabilities.py) — gated
# action kinds, reserved utils, the write_util approval level, previous-run read depth. The two
# stay consistent via the web layer's cascades: activating a doc switches on what its
# `requires:` names; switching a capability off deactivates the docs requiring it.
# `messaging-*` (the personal channels) and `shell` (the escape-hatch ACTION KIND) stay
# opt-in; a settings PATTERN decides what a routine holds (docs/patterns.md). These are
# only what a routine with no list of its own means. Calling utils, the memory notebook, its
# own scripts and reading its last run are BASE behaviour — no permission, nothing to switch.
# A default added here reaches a routine with no list of its own at once (this IS its list);
# one holding its own list takes it on like any other settings change — proposed as a pending
# change, kept or dropped by the person (docs/patterns.md), never written at boot.
DEFAULT_PERMISSIONS = ["util-authoring"]
# What a routine with no `capabilities:` block of its own MEANS. The settings are named
# because two of them are not off: `runs: last` is every routine's floor (D96) and the local
# reminder store is on, because a caution a run leaves itself about its own actions is
# ordinary conduct and a layer nobody switches on never learns anything. New utils ask for
# approval, revisions do not (the operator approved 55 of 56 revisions and declined 8 of 21
# creations — the approval belongs where the answers are decisions).
DEFAULT_CAPABILITIES = {"actions": ["write_util", "revise_util"], "utils": [],
                        "confirm": "creations", "runs": "last", "reminders": "local"}
# RULES every routine holds unless its settings say otherwise — the conduct every kind of work
# meets (a pattern adds the rules of its KIND of work on top). A rule is a GENERAL rule —
# principle prose the run applies to its own particular case — and it lives in ONE place, the
# library. A routine holds slugs, not copies: `rules:` in routine.yaml; the prompt names each
# held rule with the one line saying when it applies. The run reads the prose on demand
# (`read_rule`). Read-only to every run; only the USER changes the set or the prose (the
# Library tab). Improvement of the RULES THEMSELVES is the rules-review meta routine's job —
# it observes how runs actually interpreted each one and proposes revisions.
DEFAULT_RULES = ["evidence-discipline", "ask-policy", "fix-the-cause", "problem-routing",
                 "decision-record", "web-research", "outcome-first"]
# Each routine picks its own models: the MAIN orchestrator loop, the model TOOL_CALLs (the
# `llm` action) use, and an OPTIONAL UNCENSORED model a refused `llm` tool-call is
# re-referred to. An unset uncensored role takes the instance's `system_uncensored_model`
# (never `system_model`: a refusal referred to the censored default is pointless); `off`
# (UNCENSORED_OFF) switches referral off for one routine.
# The per-routine SUBROUTINE role is RETIRED (user order 2026-08-22): spawned/subtask
# children run the routine's MAIN model by default, and a call may override per child —
# the action's `model` field takes a role OR a catalog model name (`list_models` shows
# them). The loader tolerates a leftover models.subroutine key as an advisory problem.
# The SUPERVISOR role (D164) is the escalation ladder's overseer — the model a rung's
# supervisory child runs on. It defaults to `main`, so leaving it unset preserves exactly the
# behaviour the ladder had when it pinned `main` in code, and setting it lets the overseer be
# a different model from the worker it judges. The operator accepted the trade that comes with
# it: a weaker-than-worker overseer becomes configurable. It falls back to MAIN rather than to
# the server's system model, because an overseer resolved to a model nobody chose for this
# routine judges with less context than the run it is judging.
MODEL_KINDS = ("main", "tool_call", "uncensored", "supervisor")
# The two roles that name a DECISION model (config/decisionconf.py) instead of a chat one: the
# routine's default for a `decide` call, and its default for a call that carries images. Kept
# apart from MODEL_KINDS because every chat-role reader resolves through the chat catalog, and
# a decision model there would be a name it cannot find. Both sit in the same `models:` map.
DECISION_ROLES = ("decision", "decision_media")


def supervisor_role(models: dict[str, str] | None) -> str:
    """Which role a SUPERVISORY child actually resolves through (D164): its own, once someone
    has configured one, else the routine's MAIN. A pure function of the `models:` map so every
    reader — the child builder, the discovery surface — applies one rule, and so an unset role
    takes a path that already exists instead of a second resolution route.
    """
    return "supervisor" if (models or {}).get("supervisor") else "main"


def role_default_model(server: object, role: str) -> tuple[str, str]:
    """(catalog name, effort) an UNSET chat role falls back to — the instance's own default.

    One function, because three readers apply this precedence and a copy drifts: the engine's
    resolution (`endpoints.for_model_chain`), the readouts that report a routine's pair
    (`readmodels/stats/stats.py`, `verifier_model.py`, `conformance.py`) and the console's
    blank-option label. `readmodels/stats/stats.py` resolved `main` ALONE, which is why a
    per-routine readout showed one model and the pair read identical however the instance was
    configured.

    `tool_call` prefers `system_tool_call_model` (D230), then falls through to `system_model`
    exactly as before; `uncensored` takes `system_uncensored_model` and nothing else. Either
    field UNSET changes nothing for anybody: no routine's behaviour moves until it is set.

    The precedence is deliberately NOT the one D164 gave `supervisor`. That role falls back to
    the routine's own MAIN because "an overseer resolved to a model nobody chose for this routine
    judges with less context than the run it is judging" — an argument about JUDGING the run.
    `tool_call` is the cheap mechanical half (the `llm` action, a `role_swap: cheap` turn), and
    the operator's purpose for it is explicitly that it be a CHEAPER model than main: resolving
    it through `main` would make `role_swap: cheap` a no-op by construction, which is the defect
    D230 exists to end rather than a property to preserve. The one judging use of the role — the
    claim verifier (`verifier_model.py`) — WANTS a model that is not main, so it reads the same
    way.

    `getattr`, not an attribute read: `rsched validate`'s own tests hand these readers a minimal
    stand-in carrying only the fields they need, and a hard read there fails a command for a
    question it was not asked.
    """
    if role == "tool_call" and (name := getattr(server, "system_tool_call_model", "") or ""):
        return name, getattr(server, "system_tool_call_effort", "") or ""
    if role == "uncensored":
        # no fall-through to `system_model`: referring a refusal to the censored default is
        # pointless, so an unset instance default means referral off
        return (getattr(server, "system_uncensored_model", "") or "",
                getattr(server, "system_uncensored_effort", "") or "")
    return (getattr(server, "system_model", "") or "",
            getattr(server, "system_effort", "") or "")


#: The `models.uncensored` value that switches referral OFF for one routine even when the
#: instance names an uncensored default — an unset role takes the default, so "off" must be
#: a value of its own.
UNCENSORED_OFF = "off"


def uncensored_model(server: object, models: dict[str, str] | None) -> str:
    """The catalog name a routine's uncensored role resolves to, or "" for referral off: the
    routine's own name, else the instance's `system_uncensored_model`; `UNCENSORED_OFF` wins
    over both.
    """
    own = str((models or {}).get("uncensored") or "")
    if own == UNCENSORED_OFF:
        return ""
    return own or role_default_model(server, "uncensored")[0]


ROUTINE_MODEL_ROLES = MODEL_KINDS + DECISION_ROLES
# REASONING EFFORT is a setting of its own, beside the model it applies to — never a second
# catalog entry per level (the catalog once carried "Opus high", "Opus xhigh", … as five rows
# of one model, and every routine that wanted another level needed another row). A routine
# sets `efforts: {role: level}` for the chat roles; the server sets `system_effort` for the
# system model. A role with no level takes the provider's own default. The five names are the
# `anthropic` wire's; the `openai` kind folds xhigh/max into its own top level.
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
# How much of the model's thinking lands ON PAPER — the persistent prose channel (`say`,
# plus a notes-file discipline at the top stop). Ordered stops, not a continuum: models
# follow qualitatively distinct contracts, not "verbosity 0.7". Composer wording per stop
# lives in engine/prompt/deliberation.py. Distinct from a model's `effort` (ephemeral thinking,
# thrown away between turns); deliberation is ink, effort is scratch paper. The value
# lives in TUNING (tuning.yaml, recipe-classed: the improver may edit it under its
# fs_write_root; routine.yaml stays the user's sealed authority config). User-set via
# the routine page / creation flow / conversation panel; mid-run via control.json.
DELIBERATION_LEVELS = ("terse", "standard", "deliberate", "think-on-paper")
DEFAULT_DELIBERATION = "standard"
# The escalation ladder's USER half (routine.yaml) — whether a run is supervised at all and how
# high the ladder may go. Ships OFF: no live routine changes behaviour at the release, the fleet
# is opted in per routine. `rung_height` is the ladder's HEIGHT IN RUNGS — the recursion limit,
# the deepest a supervisory child may sit. 3 is the design's SEMANTIC ceiling, not a budget — by
# the third rung the distinct questions (is the work drifting · is the supervision any good · is
# the goal still worth it) are exhausted and a fourth re-derives one already answered. The turn
# interval and the rung's own turn cap are machine-tunable and live in tuning.yaml instead.
DEFAULT_LADDER = {"enabled": False, "rung_height": 3}
LADDER_KEYS = frozenset(DEFAULT_LADDER)
# `n`, the ladder's TURN INTERVAL: turns between escalations, a CEILING on the interval and never
# a metronome (three events pull a rung forward). 50 rather than the design's 15 — escalating
# less often on an unproven mechanism is the cheaper way to learn whether the verdicts are worth
# anything (operator, 2026-10-22). The rung's own turn cap is DERIVED from it
# (engine/ladder.oversight_turns_for): a sublinear read plus a constant judge, because a rung's
# cost has a read term that grows with `n` and a judging term that does not. The design's
# `oversight_turns = n` priced both as scaling, which is the 2×-the-worker ceiling it itself
# calls "the objection that decides the feature"; a fixed cap prices both as fixed and starves
# the read at large `n` into `oversight_no_directive` — supervision that silently does nothing.
DEFAULT_TURN_INTERVAL = 50
# tuning.yaml's whole vocabulary: a key not named here is reported and dropped, never applied.
# `oversight_turns` is in it so the derived cap can be overridden per routine — the knobs live in
# tuning rather than config precisely so a meta-routine can raise them on measured evidence.
TUNING_KEYS = ("deliberation", "ladder_turn_interval", "oversight_turns")
# Endpoints are stateless HTTP transports; subscription authentication lives in the proxy.
EndpointKind = Literal["openai", "anthropic"]
SchemaMode = Literal["json_schema", "none"]
ENDPOINT_KINDS = get_args(EndpointKind)
SCHEMA_MODES = get_args(SchemaMode)
# Kinds whose models are multimodal by construction, so a catalog model on an endpoint of this
# kind defaults to native image/PDF input unless the model says otherwise (the `anthropic`
# Messages API supports image blocks, including through compatible proxies).
# `openai` varies per model (GLM is text-only, GPT-4o/Gemini aren't) so it defaults OFF — the
# user flips `multimodal` on for the specific catalog model (see ModelConfig).
NATIVE_MM_KINDS = {"anthropic"}
# The secrets-store / env-file variable an endpoint's key is looked up under when the
# config doesn't set `key_var`. Per KIND: an openai endpoint must never default to the
# Anthropic key. Subscription proxies use their own client keys.
KEY_VAR_DEFAULTS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
# The output cap a resolved model falls back to when neither the catalog model nor its
# endpoint sets max_tokens. Generous on purpose: reasoning models need room to think AND
# answer — a provider's small default can swallow the content entirely. Settings flags
# models still riding this fallback so the real per-model limit gets configured.
DEFAULT_MODEL_MAX_TOKENS = 16_384
# The context window an endpoint lends a catalog model that neither sets one nor has one
# discovered from its provider (endpoints/catalog/limits.py) — the floor of that precedence chain.
DEFAULT_CONTEXT_TOKENS = 25_000

def _home_path(v: object) -> object:
    """A path string with `~` and $VARS expanded. `~name` for an account that does not exist
    makes pathlib raise RuntimeError, which pydantic passes through rather than reporting —
    so it is turned into the ValueError every other bad value is.
    """
    if not isinstance(v, str):
        return v
    try:
        return expand(v)
    except RuntimeError as exc:
        raise ValueError(f"cannot expand {v!r} ({exc})") from exc


# YAML-friendly coercions: a bare `key:` (null) reads as the empty string; path strings
# expand `~` and $VARS.
BlankableStr = Annotated[str, BeforeValidator(lambda v: "" if v is None else v)]
HomePath = Annotated[Path, BeforeValidator(_home_path)]


class _Config(BaseModel):
    # validate_by_name: an aliased field (schedule.cron → `cron`) also loads by its own name —
    # a model_dump handed to another process (the gate's preparation child) round-trips.
    model_config = ConfigDict(extra="ignore", validate_by_name=True,
                              coerce_numbers_to_str=True)


def _known_tz(v: str) -> str:
    """Shared tz validator: a typo'd zone must surface as a config problem at load/save
    time, not as a ZoneInfoNotFoundError inside the scheduler tick.
    """
    import zoneinfo

    try:
        zoneinfo.ZoneInfo(v)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone {v!r}") from exc
    return v


def default_tz() -> str:
    """The zone a schedule is in when none was named: the SERVER's (`schedule.server_tz`).

    It is the zone the console's schedule editor speaks and the one every friendly-schedule
    save writes beside the cron, so a routine.yaml that names no zone and one saved from the
    page mean the same clock. A source `ZoneInfo` cannot load (a POSIX `TZ` string) is skipped
    by `server_tz` itself, which ends in UTC when no source names a zone; the check here is the
    backstop, because a default is never validated and an unknown zone reaching the scheduler
    unwinds its tick.
    """
    from .schedule import server_tz

    try:
        return _known_tz(server_tz())
    except ValueError:
        return "UTC"


def _drop(data: dict, loc: tuple) -> None:
    """Remove what an error location names from the raw input: a key from its mapping or an
    item from its list. Where the location runs on past the raw value (a union member's tag),
    the value itself goes. Dropping only mapping keys left a bad list ITEM in place, so its
    error came back every round until the whole config fell back to the defaults.
    """
    parent: dict | list | None = None
    key: Any = None
    node: Any = data
    for step in loc:
        if not isinstance(node, (dict, list)):
            break
        try:
            node, parent, key = node[step], node, step
        except (KeyError, IndexError, TypeError):   # not there, or a tag past the raw value
            break
    if isinstance(parent, dict):
        parent.pop(key, None)
    elif isinstance(parent, list):
        del parent[key]


def _problem_lines(exc: ValidationError, prefix: tuple[str, ...] = ()) -> list[str]:
    """One `<where>: <what>` line per validation error — the shape of every loader problem.
    A message that already names its own place (the gate kit's `run_gate.checks[0]: …`) is
    not prefixed with it a second time.
    """
    out: list[str] = []
    for err in exc.errors():
        where = ".".join(str(p) for p in (*prefix, *err["loc"])) or "(root)"
        msg = err["msg"].removeprefix("Value error, ")
        out.append(msg if msg.startswith(where) else f"{where}: {msg}")
    return out


def _validate_lenient(model: type[_Config], data: dict, problems: list[str]):
    """model_validate that degrades per key: report every invalid key or list item, drop it
    (or its parent, when a required subfield is missing) and retry so the rest still loads.
    Works on its own copy, so a drop never reaches the caller's raw document.
    """
    data = copy.deepcopy(data)
    for round_no in range(4):
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            if round_no == 0:  # later rounds only see errors derived from a drop
                problems.extend(_problem_lines(exc))
            # last first: pydantic reports a list's items in order, so dropping from the end
            # keeps the indexes of the errors still to drop in that list valid
            for err in reversed(exc.errors()):
                loc = err["loc"][:-1] if err["type"] == "missing" else err["loc"]
                if not loc:
                    return None
                _drop(data, loc)
    return None
