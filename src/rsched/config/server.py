"""The instance config (`~/.config/routine-scheduler/config.yaml`): `ServerConfig`, its lenient
loader, and the one walk of a catalog model's fallback chain.

The loader never fails: an unreadable or invalid file loads as the defaults, and every
unknown key, invalid value and dangling cross-reference comes back as a problem line.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import Field

from rsched.core.paths import config_file, expand, read_yaml

from .base import EFFORT_LEVELS
from .decisions import DecisionEndpointConfig, DecisionModelConfig, decision_problems
from .lenient import BareOff, BlankableStr, ConfigModel, HomePath, validate_lenient
from .machine_network import MachineNetwork, closed, read_rule
from .machines import MachineConfig
from .models import EndpointConfig, GatewayConfig, ModelConfig

#: How hard the jail is insisted on: `strict` refuses the call it cannot jail, `permissive` runs
#: it bare and says so, `off` never engages.
IsolationMode = Annotated[Literal["strict", "permissive", "off"], BareOff]

#: The mapping sections whose entries are models of their own, by section.
_ENTRY_SECTIONS: dict[str, type[ConfigModel]] = {
    "endpoints": EndpointConfig, "gateways": GatewayConfig, "models": ModelConfig,
    "machines": MachineConfig, "decision_endpoints": DecisionEndpointConfig,
    "decision_models": DecisionModelConfig,
}
_EFFORT_FIELDS = ("system_effort", "compaction_effort", "system_tool_call_effort",
                  "system_uncensored_effort")
_OPTIONAL_MODEL_FIELDS = ("compaction_model", "system_tool_call_model",
                          "system_uncensored_model")


class ServerConfig(ConfigModel):
    """The instance config: bind and auth, the homes (routines, conversations, background
    tasks, the one library repo, this source repo), the deployment's addresses, the model,
    machine and decision catalogs, and the instance's default models.
    """

    bind: str = "127.0.0.1"
    port: int = Field(8321, ge=1, le=65535)
    # The human/web credential: everything.
    token: BlankableStr = ""
    # The second bearer tier, injected into util subprocesses as RSCHED_API_TOKEN: read-only
    # against the API plus an explicit non-config allowlist (web/auth.py), so no run rewrites
    # routine config over HTTP. Empty = the tier is off and the engine injects nothing.
    routine_token: BlankableStr = ""
    routines_home: HomePath = Field(default_factory=lambda: expand("~/routines"))
    # Conversations are routine-shaped dirs under their OWN home: schedule-less,
    # un-versioned, one continuous run continued in place.
    conversations_home: HomePath = Field(default_factory=lambda: expand("~/conversations"))
    # Detached background tasks too: daemon-managed, each `routine.yaml` records its `owner`
    # conversation, deleted after delivery.
    background_home: HomePath = Field(default_factory=lambda: expand("~/background"))
    # ONE git repo holding workflows/, rules/, permissions/, playbooks/, utils/ — the library.
    libraries_home: HomePath = Field(
        default_factory=lambda: expand("~/.local/share/routine-scheduler-libraries"))
    libraries_remote: BlankableStr = ""  # clone-from / sync-to for the library repo
    # The CHECKOUT ROOT, not the package root (`src/rsched/config/server.py` → parents[3]).
    # The Help tab's guides, its staleness stamp and the Source settings panel all glob
    # repo-relative paths off it, and each fails SILENTLY one level too shallow.
    source_repo: HomePath = Field(default_factory=lambda: Path(__file__).resolve().parents[3])
    source_remote: BlankableStr = ""     # optional: self-audit's push target for code commits
    github_client_id: BlankableStr = ""  # OAuth client_id for the device flow (default: gh CLI's)
    # The external base URL a browser reaches this instance at, used to build OAuth redirect
    # URIs. Not derivable from bind/port (the listen address); empty, the connect flow
    # refuses to start an auth-code flow. See docs/oauth-connections.md.
    public_url: BlankableStr = ""
    # Where a human can WATCH the shared signed-in browser the routines drive (a noVNC page).
    # An address of the deployment, like `public_url`; empty = the console shows no screen.
    browser_view_url: BlankableStr = ""
    # The noVNC page every screen in the virtual machine is relayed from (docs/machine.md);
    # empty = the console names those screens and can show none.
    machine_view_url: BlankableStr = ""
    # The run semaphore's size: 0 would start no run ever.
    max_concurrent_runs: int = Field(2, ge=1)
    registry_rescan_s: int = Field(30, ge=1)
    # The Landlock jail every util subprocess runs in (docs/sandboxing.md): `permissive`
    # warns and runs unsandboxed where the kernel cannot jail, `strict` refuses. Secrets
    # scoping applies in every mode — it needs no kernel support.
    sandbox: IsolationMode = "permissive"
    # THE virtual machine, one for the instance: where the commands of a routine with
    # `isolation: vm` run. What they may reach there; None = the file's rule cannot be read, and
    # then nothing runs in the machine.
    machine_network: MachineNetwork | None = Field(default_factory=closed)
    machine_memory_mb: int = Field(4096, ge=1024)
    # Minutes without anything needing it before the machine is suspended to disk.
    machine_idle_suspend_min: int = Field(5, ge=1)
    # Routine screens open at once.
    machine_max_screens: int = Field(3, ge=1)
    # Hours after a boot from which the next use starts a clean system instead of resuming.
    machine_fresh_boot_h: int = Field(24, ge=1)
    endpoints: dict[str, EndpointConfig] = Field(default_factory=dict)
    gateways: dict[str, GatewayConfig] = Field(default_factory=dict)
    # The model CATALOG: name → a provider model bound to an endpoint. Routines,
    # conversations and the defaults below all reference an entry by NAME.
    models: dict[str, ModelConfig] = Field(default_factory=dict)
    machines: dict[str, MachineConfig] = Field(default_factory=dict)
    # The model for machine work that is not a routine yet (workflow generation, the
    # new-routine clarify flow), and what a routine's unset role falls back to
    # (`base.role_default_model`). Each `*_effort` is the level its model runs at; blank =
    # the provider's default.
    system_model: str = ""
    system_effort: str = ""
    # The fleet default for the TOOL_CALL role — the cheap half of every routine's work.
    # Blank falls through to `system_model`.
    system_tool_call_model: str = ""
    system_tool_call_effort: str = ""
    # The fleet default for the UNCENSORED role: where a refusal is referred for a routine
    # naming none. Blank = referral off; never falls through to `system_model`.
    system_uncensored_model: str = ""
    system_uncensored_effort: str = ""
    # The post-run REVIEW LEG (engine/finish/reviewleg.py), one fleet switch; off = never runs.
    review_leg: bool = True
    # Background history archival only; blank keeps automatic tool-call/main routing.
    compaction_model: str = ""
    compaction_effort: str = ""
    # The DECISION catalog (config/decisions.py). `decision_model` is a call's default;
    # `decision_media_model` the default for a call carrying images (blank →
    # `decision_model`, which must then take them).
    decision_endpoints: dict[str, DecisionEndpointConfig] = Field(default_factory=dict)
    decision_models: dict[str, DecisionModelConfig] = Field(default_factory=dict)
    decision_model: str = ""
    decision_media_model: str = ""
    # The file this config was loaded from; the settings writer rewrites it (config/store.py).
    source: Path | None = None

    @property
    def rules_home(self) -> Path:
        """The library repo's rules/ subdir — the ONE copy of every general rule."""
        return self.libraries_home / "rules"

    @property
    def permissions_home(self) -> Path:
        """The library repo's permissions/ subdir (engine-enforced capabilities)."""
        return self.libraries_home / "permissions"

    @property
    def reminders_home(self) -> Path:
        """The library repo's reminders/ subdir — the curated consequence reminders, one
        file each. A routine's own reminders live in its state/, never here.
        """
        return self.libraries_home / "reminders"


def chain_names(server: ServerConfig, name: str) -> list[str]:
    """A catalog model plus its fallbacks TRANSITIVELY, breadth-first in declaration order,
    over names alone; `[]` for a name the catalog does not carry. Needs no endpoint and
    raises nothing, so it runs on a broken config.

    The ONE walk: the engine's resolution and the failover checks both read it, so they
    cannot disagree about a chain. Breadth-first because a model's own alternatives come
    before its fallbacks' ones; a self-reference, a duplicate and a name absent from the
    catalog are skipped (the loader reports each), so a bad entry never truncates the chain.
    """
    if name not in server.models:
        return []
    chain = [name]
    seen = {name}
    queue = list(server.models[name].fallbacks)
    while queue:
        fb = queue.pop(0)
        if fb in seen or fb not in server.models:
            continue
        seen.add(fb)
        chain.append(fb)
        queue.extend(f for f in server.models[fb].fallbacks if f not in seen)
    return chain


def _unknown_key_problems(raw: dict) -> list[str]:
    """One line per key nothing reads, at the top level and inside each catalog entry — the
    models ignore extras, so without this a misspelled key reverts to its default unseen.
    """
    problems = [f"{key}: unknown config.yaml key — check the spelling (ignored)"
                for key in sorted(set(raw) - set(ServerConfig.model_fields))]
    for section, cls in _ENTRY_SECTIONS.items():
        entries = raw.get(section)
        if isinstance(entries, dict):
            for name, entry in entries.items():
                if isinstance(entry, dict):
                    problems.extend(f"{section}.{name}.{key}: unknown key (ignored)"
                                    for key in sorted(set(entry) - set(cls.model_fields)))
    return problems


def _cross_reference_problems(cfg: ServerConfig) -> list[str]:
    """What the entries and pointers get wrong about each other. An effort that is no level
    is also reset to blank; every other finding leaves the value as written.
    """
    problems: list[str] = []
    for name, ep in cfg.endpoints.items():
        if ep.gateway and ep.gateway not in cfg.gateways:
            problems.append(f"endpoints.{name}: gateway {ep.gateway!r} is not configured")
    for name, mc in cfg.models.items():
        if mc.endpoint not in cfg.endpoints:
            problems.append(f"models.{name}: endpoint {mc.endpoint!r} is not configured")
        for fb in mc.fallbacks:
            if fb == name:
                problems.append(f"models.{name}: fallbacks must not name the model itself")
            elif fb not in cfg.models:
                problems.append(f"models.{name}: fallback {fb!r} is not a catalog model")
    if cfg.system_model and cfg.system_model not in cfg.models:
        problems.append(f"system_model: {cfg.system_model!r} is not a catalog model")
    for field in _EFFORT_FIELDS:
        if getattr(cfg, field) and getattr(cfg, field) not in EFFORT_LEVELS:
            problems.append(f"{field}: {getattr(cfg, field)!r} is not one of "
                            f"{', '.join(EFFORT_LEVELS)} (ignored)")
            setattr(cfg, field, "")
    problems.extend(f"{field}: {getattr(cfg, field)!r} is not a catalog model"
                    for field in _OPTIONAL_MODEL_FIELDS
                    if getattr(cfg, field) and getattr(cfg, field) not in cfg.models)
    return problems + decision_problems(cfg)


def load_server_config(path: Path | None = None) -> tuple[ServerConfig, list[str]]:
    """(config, problems) for `path`, or for the instance's own config file. Always a
    config: one that cannot be read or parsed loads as the defaults, with the reason.
    """
    path = path or config_file()
    problems: list[str] = []
    raw: object = {}
    if path.exists():
        try:
            raw = read_yaml(path, {})
        except yaml.YAMLError as exc:
            return ServerConfig(source=path), [f"{path}: invalid YAML: {exc}"]
        except OSError as exc:
            # a sandboxed util jail denies the server config on purpose: say so, no traceback
            return ServerConfig(source=path), [
                (f"{path}: unreadable ({exc}) — a sandboxed run cannot read the server config; "
                 "run this from an unjailed shell"),
            ]
    else:
        problems.append(f"{path}: not found (using defaults; `rsched daemon` writes one at "
                        "first boot)")
    if not isinstance(raw, dict):
        return ServerConfig(source=path), [f"{path}: expected a mapping at top level"]

    problems += _unknown_key_problems(raw)
    # The network rule is judged whole and apart: the lenient loader would drop a bad entry and
    # keep the rest, which under `block` opens what the entry closed.
    rest = {key: value for key, value in raw.items() if key != "machine_network"}
    cfg = validate_lenient(ServerConfig, {**rest, "source": path}, problems) \
        or ServerConfig(source=path)
    if "machine_network" in raw:
        cfg.machine_network, rule_problems = read_rule(raw["machine_network"])
        problems += rule_problems
    for section in _ENTRY_SECTIONS:
        for name, entry in getattr(cfg, section).items():
            entry.name = name
    return cfg, problems + _cross_reference_problems(cfg)
