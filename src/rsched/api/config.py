"""The instance's settings as the engine reads them, and what a routine's resolve to against them.

No answer carries a credential: the instance's keys and tokens are blanked, and a model resolves
without its endpoint's key.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rsched.config import ModelRef, RoutineConfig, ServerConfig
from rsched.config import load_server_config as _load_server_config
from rsched.config.base import DEFAULT_BUDGETS, MODEL_KINDS, supervisor_role
from rsched.endpoints import EndpointError, resolve
from rsched.endpoints.catalog import limits
from rsched.engine.actions.kindsurface import effective_kinds
from rsched.engine.actions.schema.kindprose import kind_bullets
from rsched.permissions import capabilities
from rsched.permissions.grantpolicy import load_policy

from .access import readable, require_listable, require_readable


@dataclass(frozen=True)
class ResolvedModel:
    """One catalog model as a call would use it. `context_tokens` and `max_tokens` are None when
    the instance's record of discovered limits exists and this script may not read it.
    """

    name: str                    # the catalog name
    endpoint: str                # the configured endpoint that serves it
    model: str                   # the provider's model id
    effort: str | None           # the reasoning effort; None = the provider's default
    multimodal: bool
    context_tokens: int | None   # the whole window
    max_tokens: int | None       # the output cap


@dataclass(frozen=True)
class Reservations:
    """What the library's permission documents reserve, each with the slugs of those documents. A
    routine whose `capabilities:` does not switch a reserved util, verb or action on is refused it.
    """

    utils: dict[str, tuple[str, ...]]             # util -> the documents that reserve all of it
    verbs: dict[str, dict[str, tuple[str, ...]]]  # util -> verb -> documents; other verbs are open
    actions: dict[str, tuple[str, ...]]           # as `capabilities.actions` names it -> documents


def load_server_config(path: Path | None = None) -> tuple[ServerConfig, list[str]]:
    """`(config, problems)` of the instance's config.yaml, or of the file at `path`, with every
    token and key blank. Never fails: a file that cannot be read is the defaults and a problem
    line.
    """
    server, problems = _load_server_config(path)
    server.token = server.routine_token = ""
    for endpoint in server.endpoints.values():
        endpoint.api_key = ""
    for decision_endpoint in server.decision_endpoints.values():
        decision_endpoint.api_key = ""
    return server, problems


def _resolved(server: ServerConfig, ref: ModelRef) -> ResolvedModel:
    context, output = ref.context_tokens, ref.max_tokens
    known = readable(limits.cache_path(server.routines_home))
    typed = server.models[ref.name]
    return ResolvedModel(
        name=ref.name, endpoint=ref.endpoint, model=ref.model, effort=ref.effort,
        multimodal=ref.multimodal,
        context_tokens=context if known else typed.context_tokens,
        max_tokens=output if known else typed.max_tokens)


def resolve_model(server: ServerConfig, name: str, effort: str | None = None) -> ResolvedModel:
    """The catalog model `name`. LookupError when the catalog does not carry it, or its endpoint
    is not configured.
    """
    try:
        return _resolved(server, resolve.resolve_ref(server, name, effort))
    except EndpointError as exc:
        raise LookupError(str(exc)) from exc


def resolve_role(server: ServerConfig, routine: RoutineConfig, role: str) -> list[ResolvedModel]:
    """The models behind one of a routine's chat roles (`MODEL_KINDS`), the primary first and its
    fallbacks after it. [] for `uncensored` when referral is off. LookupError when nothing serves
    the role, ValueError for a name that is no chat role.

    What is CONFIGURED: which member serves right now depends on failures only the engine knows.
    """
    if role not in MODEL_KINDS:
        raise ValueError(f"{role!r} is no chat role (one of {', '.join(MODEL_KINDS)})")
    try:
        if role == "uncensored":
            refs = resolve.uncensored_ref_chain(server, routine.models, routine.efforts)
        else:
            asked = supervisor_role(routine.models) if role == "supervisor" else role
            refs = resolve.role_ref_chain(server, asked, routine.models, routine.efforts)
    except EndpointError as exc:
        raise LookupError(str(exc)) from exc
    return [_resolved(server, ref) for ref in refs]


def allowed_actions(server: ServerConfig, routine: RoutineConfig) -> tuple[str, ...]:
    """The action kinds the routine's own settings let its runs take, in `ACTION_KINDS` order —
    before what one run's workflow or an answer of the operator's changes.
    """
    policy = load_policy(server.permissions_home, routine.permissions, routine.capabilities,
                         grants_map=routine.grants)
    return tuple(effective_kinds(None, policy))


def reservations(server: ServerConfig) -> Reservations:
    """What the documents under the instance's `permissions/` reserve; empty for a library without
    any. PermissionError when the folder or one of its documents may not be read: a document left
    out would show what it reserves as open to every routine.
    """
    home = server.permissions_home
    require_listable(home)
    for doc in home.glob("*.md"):
        require_readable(doc)
    policy = load_policy(home, None)
    return Reservations(utils=policy.gated_utils, verbs=policy.gated_verbs,
                        actions=policy.kind_sources)


def effective_settings(routine: RoutineConfig) -> dict[str, str]:
    """Every setting of the routine's `capabilities:` under its key there, at the value the engine
    enforces: one that is left out, or not valid, has the value the engine puts in its place.
    """
    held, _ = capabilities.normalize_capabilities(routine.capabilities)
    return capabilities.effective_settings(held)


def kind_prose(kind: str) -> str:
    """What a run is told one action kind is for, at the default budgets; "" for a kind with no
    paragraph of its own.
    """
    return kind_bullets([kind], ask_timeout_min=DEFAULT_BUDGETS["ask_timeout_min"])
