"""Server config (~/.config/routine-scheduler/config.yaml) and routine.yaml loading.

Both loaders validate through pydantic, leniently: every invalid key is reported into a
problems list (so callers — registry, `rsched validate` — can show all of them at once)
and falls back to its default — an invalid list item is dropped from its list — instead of
failing the whole load.

A package since the overhaul (base vocabulary / transport catalog / server / routine),
re-exporting the same public names the old single module carried — `from rsched.config
import X` is unchanged for every consumer.
"""

from .base import (
    DECISION_ROLES,
    DEFAULT_BUDGETS,
    DEFAULT_CAPABILITIES,
    DEFAULT_CONTEXT_TOKENS,
    DEFAULT_DELIBERATION,
    DEFAULT_MODEL_MAX_TOKENS,
    DEFAULT_PERMISSIONS,
    DEFAULT_RULES,
    DELIBERATION_LEVELS,
    EFFORT_LEVELS,
    ENDPOINT_KINDS,
    KEY_VAR_DEFAULTS,
    MODEL_KINDS,
    NATIVE_MM_KINDS,
    ROUTINE_MODEL_ROLES,
    SCHEMA_MODES,
    UNCENSORED_OFF,
    BlankableStr,
    EndpointKind,
    HomePath,
    SchemaMode,
    default_tz,
    role_default_model,
    uncensored_model,
)
from .decisionconf import (
    DECISION_PROTOCOLS,
    DecisionEndpointConfig,
    DecisionModelConfig,
)
from .modelconf import EndpointConfig, GatewayConfig, MachineConfig, ModelConfig, ModelRef
from .routine import RoutineConfig, load_routine
from .server import ServerConfig, chain_names, load_server_config
from .tuning import load_tuning, write_tuning

__all__ = [
    "DECISION_PROTOCOLS",
    "DECISION_ROLES",
    "DEFAULT_BUDGETS",
    "DEFAULT_CAPABILITIES",
    "DEFAULT_CONTEXT_TOKENS",
    "DEFAULT_DELIBERATION",
    "DEFAULT_MODEL_MAX_TOKENS",
    "DEFAULT_PERMISSIONS",
    "DEFAULT_RULES",
    "DELIBERATION_LEVELS",
    "EFFORT_LEVELS",
    "ENDPOINT_KINDS",
    "KEY_VAR_DEFAULTS",
    "MODEL_KINDS",
    "NATIVE_MM_KINDS",
    "ROUTINE_MODEL_ROLES",
    "SCHEMA_MODES",
    "UNCENSORED_OFF",
    "BlankableStr",
    "DecisionEndpointConfig",
    "DecisionModelConfig",
    "EndpointConfig",
    "EndpointKind",
    "GatewayConfig",
    "HomePath",
    "MachineConfig",
    "ModelConfig",
    "ModelRef",
    "RoutineConfig",
    "SchemaMode",
    "ServerConfig",
    "chain_names",
    "default_tz",
    "load_routine",
    "load_server_config",
    "load_tuning",
    "role_default_model",
    "uncensored_model",
    "write_tuning",
]
