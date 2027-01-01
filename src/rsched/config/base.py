"""The vocabulary a routine's settings are written in — the defaults a silent `routine.yaml`
means, the model roles, the levels, the ladder and tuning keys — and how an unset role resolves.

One definition each: every loader, writer, readout and console control imports from here, so
a default or a role name cannot drift between them.
"""

from __future__ import annotations

from typing import Literal

DEFAULT_BUDGETS = {
    # bounds ONE resume window; a resume re-bases it
    "max_turns": 60,
    # the cumulative ceiling across every resume window: 0 = derived from max_turns
    # (engine/budgets/ledger.TOTAL_TURN_MULTIPLE), -1 = deliberately unlimited
    "max_total_turns": 0,
    "max_wall_clock_min": 45,
    # -1 = unlimited, which max_wall_clock_min and max_cost honour too, so each ceiling lifts
    # on its own and max_turns stays the backstop. A finite token cap cuts legitimate work off.
    "max_total_tokens": -1,
    # whole dollars of NOTIONAL spend (endpoints/usage.dollars_spent): list price on a
    # subscription route, the provider's billed figure wherever one is reported
    "max_cost": -1,
    "max_child_runs": 8,
    "max_child_depth": 2,
    # long enough that a blocking ask outlives a working day
    "ask_timeout_min": 480,
}

#: The conduct docs (library prose in the prompt) a routine with no `permissions:` list holds.
#: Calling utils, the memory notebook, its own scripts and reading its last run are base
#: behaviour and need none; `messaging-*` and `shell` stay opt-in. A default added here reaches
#: a routine with no list at once; one holding its own list gets it as a pending change.
DEFAULT_PERMISSIONS = ["util-authoring"]

#: The machine-enforced surface (permissions/capabilities.py) a routine with no
#: `capabilities:` block means. Two settings are not off: `runs: last` is every routine's floor,
#: and the local reminder store is on because a layer nobody switches on never learns anything.
#: New utils ask for approval, revisions do not.
DEFAULT_CAPABILITIES = {"actions": ["write_util", "revise_util"], "utils": [],
                        "confirm": "creations", "runs": "last", "reminders": "local"}

#: The general rules every routine holds unless its `rules:` says otherwise — library slugs,
#: never copies: the prose lives once in the library and a run reads it with `read_rule`.
DEFAULT_RULES = ["evidence-discipline", "ask-policy", "fix-the-cause", "problem-routing",
                 "decision-record", "web-research", "outcome-first", "decision-card"]

#: The CHAT roles a routine names a catalog model for: the orchestrator loop, its cheap
#: tool calls, where a refusal is referred, and the escalation ladder's overseer.
MODEL_KINDS = ("main", "tool_call", "uncensored", "supervisor")
#: The roles naming a DECISION model (config/decisions.py): a decide call's default, and its
#: default when the call carries images. Apart from MODEL_KINDS because a chat-role reader
#: resolves through the chat catalog, where a decision model is a name it cannot find.
DECISION_ROLES = ("decision", "decision_media")
#: Every key `models:` may carry.
ROUTINE_MODEL_ROLES = MODEL_KINDS + DECISION_ROLES
#: The `models.uncensored` value that switches referral off for one routine. An unset role
#: takes the instance default, so "off" has to be a value of its own.
UNCENSORED_OFF = "off"

#: Reasoning effort, set beside the model it applies to (`efforts: {role: level}`, the server's
#: `system_effort`) — never a catalog entry per level. A role with no level takes the provider's
#: default; the names are the `anthropic` wire's, and `openai` folds xhigh/max into its top level.
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")

#: How much of the model's thinking lands on paper, as ordered stops (the wording per stop is
#: engine/prompt/deliberation.py). Distinct from effort, which is thrown away between turns.
#: The value lives in tuning.yaml.
DELIBERATION_LEVELS = ("terse", "standard", "deliberate", "think-on-paper")
DEFAULT_DELIBERATION = "standard"

#: The escalation ladder's USER half (routine.yaml `ladder:`): whether a run is supervised at
#: all, and the ladder's height in rungs. Off by default; 3 is a semantic ceiling, not a budget
#: — a fourth rung re-asks a question a lower one already answered.
DEFAULT_LADDER = {"enabled": False, "rung_height": 3}
LADDER_KEYS = frozenset(DEFAULT_LADDER)
#: The ladder's turn interval: turns between escalations, a ceiling and never a metronome. A
#: rung's own turn cap is derived from it (engine/oversight/ladder.oversight_turns_for).
DEFAULT_TURN_INTERVAL = 50
#: The floor under a rung's own turn budget, and under both turn knobs a PATCH may set: a rung
#: with fewer turns reads and finishes with nothing, which reads as `continue` — invisibly.
MIN_OVERSIGHT_TURNS = 4
#: tuning.yaml's whole vocabulary: a key not named here is reported and dropped.
#: `oversight_turns` is in it so the derived cap can be overridden per routine.
TUNING_KEYS = ("deliberation", "ladder_turn_interval", "oversight_turns")

#: Which calls of a run holding a root login are risk-rated before they run: its `remote`
#: calls to that machine, `any` tool call, or none (`off`).
RootCheck = Literal["remote", "any", "off"]
DEFAULT_ROOT_CHECK: RootCheck = "remote"

#: Where a routine's commands run: on the host in a Landlock jail, or in the instance's virtual
#: machine under a user of their own.
Isolation = Literal["landlock", "vm"]
DEFAULT_ISOLATION: Isolation = "landlock"


def supervisor_role(models: dict[str, str] | None) -> str:
    """The role a supervisory child resolves through: `supervisor` once a routine names one,
    else its `main` — never the server's system model, which nobody chose for this routine.
    """
    return "supervisor" if (models or {}).get("supervisor") else "main"


def _instance_field(server: object, name: str) -> str:
    """One `ServerConfig` field, with NO fallback value — a missing one raises.

    Every one of these is declared on the class with a "" default, so a blank means the
    operator set nothing. Reading them through a default would make a renamed or dropped field
    indistinguishable from that, and a role would silently resolve to no model at all.
    """
    return getattr(server, name) or ""


def role_default_model(server: object, role: str) -> tuple[str, str]:
    """(catalog name, effort) an UNSET chat role falls back to — the instance's own default.

    `tool_call` prefers `system_tool_call_model` and falls through to `system_model`: the role
    is the cheap mechanical half, so resolving it through the routine's `main` would make a
    cheap turn a no-op. `uncensored` takes `system_uncensored_model` and nothing else:
    referring a refusal to the censored default is pointless, so unset means referral off.
    Every reader of a routine's pair applies this one precedence.

    Read with NO fallback value. The six fields are declared on `ServerConfig`, each defaulting
    to "", and every caller passes a real one — `rsched validate` included, which opens with
    `load_server_config` and forwards that object. A `getattr(…, "")` would turn a renamed or
    dropped field into the blank that means "no default set", so the role would resolve to
    nothing and read exactly like a deliberate unset: the one answer a model resolution must
    never invent. The parameter stays `object` because this module is below `server.py`, which
    imports it, and because `rsched.api` records the signature as part of its contract.
    """
    if role == "tool_call" and (name := _instance_field(server, "system_tool_call_model")):
        return name, _instance_field(server, "system_tool_call_effort")
    if role == "uncensored":
        return (_instance_field(server, "system_uncensored_model"),
                _instance_field(server, "system_uncensored_effort"))
    return _instance_field(server, "system_model"), _instance_field(server, "system_effort")


def uncensored_model(server: object, models: dict[str, str] | None) -> str:
    """The catalog name a routine's uncensored role resolves to, or "" for referral off: the
    routine's own name, else the instance's `system_uncensored_model`; `UNCENSORED_OFF` wins
    over both.
    """
    own = str((models or {}).get("uncensored") or "")
    if own == UNCENSORED_OFF:
        return ""
    return own or role_default_model(server, "uncensored")[0]
