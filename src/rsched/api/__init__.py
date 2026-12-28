"""What a routine's own script may use of the scheduler: the one stable, documented surface.

Declare it with a `uses: rsched-api` line in the script's docstring header, then
`from rsched.api import …`. Everything offered is in `__all__`, in four groups:

- vocabulary: what a silent routine.yaml means (the DEFAULT_… constants), the model roles, the
  action kinds, the health events, the overhead buckets, the change signals;
- config (`config`): a routine's and the instance's settings as the engine reads them, which
  models a role resolves to, which actions a routine may take, what the library reserves;
- runs (`runs`): a run's events, what its turns went to, its failures, the usage stream, a
  routine's health, what a cold cache cost, whether a change helped;
- records: the change contract, written by the engine's own writer.

A function here does only what the script's jail already allows: a reader takes the path or the
config it reads, returns no credential, and raises PermissionError where the scheduler's own code
would answer "nothing"; the writer writes under the path it is given. Nothing here calls a model,
starts a run or talks to the daemon. `API_VERSION` is `<major>.<minor>`: a name is removed, or its
meaning changed, only under a new major.
"""

import os
import warnings
from types import MappingProxyType

import rsched
from rsched.config import RoutineConfig, ServerConfig, load_routine, load_tuning, role_default_model
from rsched.config.base import (
    DECISION_ROLES,
    DEFAULT_BUDGETS,
    DEFAULT_CAPABILITIES,
    DEFAULT_DELIBERATION,
    DEFAULT_ISOLATION,
    DEFAULT_LADDER,
    DEFAULT_PERMISSIONS,
    DEFAULT_ROOT_CHECK,
    DEFAULT_RULES,
    DEFAULT_TURN_INTERVAL,
    DELIBERATION_LEVELS,
    EFFORT_LEVELS,
    LADDER_KEYS,
    MIN_OVERSIGHT_TURNS,
    MODEL_KINDS,
    ROUTINE_MODEL_ROLES,
    TUNING_KEYS,
    UNCENSORED_OFF,
)
from rsched.config.models import (
    DEFAULT_CONTEXT_TOKENS,
    DEFAULT_MODEL_MAX_TOKENS,
    ENDPOINT_KINDS,
    KEY_VAR_DEFAULTS,
    NATIVE_MM_KINDS,
)
from rsched.core.actionkinds import KINDS as ACTION_KINDS
from rsched.execution.scriptapi import ENGINE_VERSION_VAR
from rsched.health.vocab import EVENTS as HEALTH_EVENTS
from rsched.health.vocab import Event as HealthEvent
from rsched.measures.changes.contract_record import write_contract
from rsched.measures.changes.signals import SIGNALS, Signal, run_signals
from rsched.measures.overhead_reading import BY_RULE, FRICTION, PROCESS, TASK
from rsched.measures.overhead_reading import THRESHOLD as OVERHEAD_THRESHOLD
from rsched.runs.usage_stream import fold_legs

from .config import (
    Reservations,
    ResolvedModel,
    allowed_actions,
    effective_settings,
    kind_prose,
    load_server_config,
    reservations,
    resolve_model,
    resolve_role,
)
from .runs import (
    cache_gap,
    classify_action,
    judge_change,
    routine_health,
    run_events,
    run_frictions,
    run_overhead,
    usage_runs,
)

API_VERSION = "2.0"

#: Every config constant offered here by name, each the very object exported under it, so a script
#: that audits them need not guess which exports are config.
CONFIG_CONSTANTS: MappingProxyType[str, object] = MappingProxyType({
    "DECISION_ROLES": DECISION_ROLES,
    "DEFAULT_BUDGETS": DEFAULT_BUDGETS,
    "DEFAULT_CAPABILITIES": DEFAULT_CAPABILITIES,
    "DEFAULT_CONTEXT_TOKENS": DEFAULT_CONTEXT_TOKENS,
    "DEFAULT_DELIBERATION": DEFAULT_DELIBERATION,
    "DEFAULT_ISOLATION": DEFAULT_ISOLATION,
    "DEFAULT_LADDER": DEFAULT_LADDER,
    "DEFAULT_MODEL_MAX_TOKENS": DEFAULT_MODEL_MAX_TOKENS,
    "DEFAULT_PERMISSIONS": DEFAULT_PERMISSIONS,
    "DEFAULT_ROOT_CHECK": DEFAULT_ROOT_CHECK,
    "DEFAULT_RULES": DEFAULT_RULES,
    "DEFAULT_TURN_INTERVAL": DEFAULT_TURN_INTERVAL,
    "DELIBERATION_LEVELS": DELIBERATION_LEVELS,
    "EFFORT_LEVELS": EFFORT_LEVELS,
    "ENDPOINT_KINDS": ENDPOINT_KINDS,
    "KEY_VAR_DEFAULTS": KEY_VAR_DEFAULTS,
    "LADDER_KEYS": LADDER_KEYS,
    "MIN_OVERSIGHT_TURNS": MIN_OVERSIGHT_TURNS,
    "MODEL_KINDS": MODEL_KINDS,
    "NATIVE_MM_KINDS": NATIVE_MM_KINDS,
    "ROUTINE_MODEL_ROLES": ROUTINE_MODEL_ROLES,
    "TUNING_KEYS": TUNING_KEYS,
    "UNCENSORED_OFF": UNCENSORED_OFF,
})

__all__ = [
    "ACTION_KINDS",
    "API_VERSION",
    "BY_RULE",
    "CONFIG_CONSTANTS",
    "DECISION_ROLES",
    "DEFAULT_BUDGETS",
    "DEFAULT_CAPABILITIES",
    "DEFAULT_CONTEXT_TOKENS",
    "DEFAULT_DELIBERATION",
    "DEFAULT_ISOLATION",
    "DEFAULT_LADDER",
    "DEFAULT_MODEL_MAX_TOKENS",
    "DEFAULT_PERMISSIONS",
    "DEFAULT_ROOT_CHECK",
    "DEFAULT_RULES",
    "DEFAULT_TURN_INTERVAL",
    "DELIBERATION_LEVELS",
    "EFFORT_LEVELS",
    "ENDPOINT_KINDS",
    "FRICTION",
    "HEALTH_EVENTS",
    "KEY_VAR_DEFAULTS",
    "LADDER_KEYS",
    "MIN_OVERSIGHT_TURNS",
    "MODEL_KINDS",
    "NATIVE_MM_KINDS",
    "OVERHEAD_THRESHOLD",
    "PROCESS",
    "ROUTINE_MODEL_ROLES",
    "SIGNALS",
    "TASK",
    "TUNING_KEYS",
    "UNCENSORED_OFF",
    "HealthEvent",
    "Reservations",
    "ResolvedModel",
    "RoutineConfig",
    "ServerConfig",
    "Signal",
    "allowed_actions",
    "cache_gap",
    "classify_action",
    "effective_settings",
    "fold_legs",
    "judge_change",
    "kind_prose",
    "load_routine",
    "load_server_config",
    "load_tuning",
    "reservations",
    "resolve_model",
    "resolve_role",
    "role_default_model",
    "routine_health",
    "run_events",
    "run_frictions",
    "run_overhead",
    "run_signals",
    "usage_runs",
    "write_contract",
]

# The files are read when the script starts, the engine's own were read when the run did: a
# release landing between the two leaves them apart, which a script can only be told.
if (_engine := os.environ.get(ENGINE_VERSION_VAR)) and _engine != rsched.__version__:
    warnings.warn(f"this run's engine is rsched {_engine}, but the scheduler on disk is now "
                  f"{rsched.__version__}: rsched.api answers for {rsched.__version__}",
                  RuntimeWarning, stacklevel=2)
