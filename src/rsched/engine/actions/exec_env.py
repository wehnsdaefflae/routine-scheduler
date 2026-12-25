"""What a util subprocess is ALLOWED TO SEE — the engine-resolved environment of one call.

The security boundary for credentials, declared-only by construction: a connection token
reaches a util iff the routine binds the provider AND the util declares the var; a machine key
iff the routine binds the machine; a routine-scoped secret shadows a central one. An unbound
connection becomes an access REQUEST, never a silent empty string.
"""

from __future__ import annotations

import json
import logging

from rsched.connections import providers
from rsched.connections import store as oauth_store
from rsched.endpoints import routine_env
from rsched.engine.asks import rootcheck
from rsched.engine.loop.run_context import RunContext
from rsched.machines import bindings, privilege
from rsched.machines.remote import REMOTE_UTIL
from rsched.secrets import store as secret_store
from rsched.utils import calltree

log = logging.getLogger("rsched.engine.actions.exec_env")


def extra_secrets(ctx: RunContext, util: str = "") -> dict[str, str]:
    """The engine-resolved, per-run values a call may receive, still under the declared-only
    gate: the routine's OWN scoped secrets, OAuth connection tokens, bound remote-machine
    details and keys, the routine's inference endpoints and its DECISION catalog. The var names
    are disjoint, so a plain merge is safe; these values WIN the `childenv.util_env` merge.

    `util` names the util a DIRECT util call runs; a script's or any other caller's is "", so a
    root machine's key is left out while the root command check is on (`_machine_env`).

    RSCHED_ROUTINE says WHO is calling — unforgeable by the caller, so a util can scope itself
    to the routine. RSCHED_API_TOKEN is always the server's read-only ROUTINE token,
    UNCONDITIONALLY overriding any store value so the primary console token can never reach a
    util: an empty routine token is injected as "" (the call fails visibly with a 401), never
    skipped, which would let the store's value through.
    """
    out = {**_routine_secrets(ctx), **_connection_env(ctx), **_machine_env(ctx, util),
           **_llm_env(ctx), **_decision_env(ctx)}
    out["RSCHED_API_TOKEN"] = str(ctx.server.routine_token or "")
    out["RSCHED_ROUTINE"] = ctx.routine.slug
    return out


def unbound_connection_request(ctx: RunContext, name: str) -> str:
    """The one-click repair route for a util that failed for want of an unbound connection —
    the route sentence, or "" when nothing is missing.

    A connection is a grant entity (`connection:<provider>`), so the run is routed to request
    it rather than narrate it. A connection granted for THIS run counts as bound.
    """
    declared = calltree.util_needs(ctx.server.libraries_home, name).secrets
    upper = {d.upper() for d in declared}
    bound = _bound_connections(ctx)
    wanted = [pid for pid in providers.provider_ids()
              if providers.access_token_var(pid) in upper]
    missing = [pid for pid in wanted if not bound.get(pid)]
    # A util may serve several connections; when one IS bound, the call had a token and failed
    # for another reason, so no request is routed.
    if not missing or len(missing) < len(wanted):
        return ""
    eid = f"connection:{missing[0]}"
    return (f'This util needs a bound {missing[0]} connection — it declares '
            f'{providers.access_token_var(missing[0])}, which the engine injects only from a '
            f'binding, and this routine has none. That is a grantable entity: ask for it with '
            f'{{"kind": "ask_user", "request": "{eid}", "question": "<why you need it>"}} '
            f'and the user can allow it in one click on the Decisions page. Do NOT explain '
            f'the missing binding in prose and move on. ')


def _bound_connections(ctx: RunContext) -> dict[str, str]:
    """The routine's EFFECTIVE OAuth bindings, {provider: account}: the config bindings plus
    this run's one-time connection grants (account in ctx.grant_args). The one reading of "does
    this run hold a connection", so token injection and request routing cannot disagree.
    """
    bound = dict(ctx.routine.connections or {})
    for eid in sorted(ctx.granted_now):
        if eid.startswith("connection:"):
            provider = eid.partition(":")[2]
            bound.setdefault(provider, str(ctx.grant_args.get(eid) or ""))
    return bound


def _connection_env(ctx: RunContext) -> dict[str, str]:
    """The effective OAuth connections resolved to {<PROVIDER>_ACCESS_TOKEN: token}. A missing
    or needs-reauth binding is simply absent (the util then fails for want of a token).
    """
    bound = _bound_connections(ctx)
    if not bound:
        return {}
    env, warnings = oauth_store.tokens_for_routine(bound)
    for w in warnings:                       # a broken binding must not fail SILENTLY
        log.warning("connections: %s", w)
    return env


def _machine_env(ctx: RunContext, util: str) -> dict[str, str]:
    """The effective remote machines (config bindings + one-time machine grants) resolved to
    RSCHED_MACHINES (connection metadata) + RSCHED_MACHINE_KEYS (private-key PEMs); only the
    reserved `remote` util declares them. An unresolvable binding is absent. A one-time grant
    covers EXEC only — mounts come with forever-bindings, made by the daemon.

    While the root command check is on, a root machine's key reaches only a DIRECT `remote`
    call (`util`), the one call that check sees; a script or util that `calls: remote` gets the
    machine's metadata without it.
    """
    bound = list(ctx.routine.machines or [])
    bound += [eid.partition(":")[2] for eid in sorted(ctx.granted_now)
              if eid.startswith("machine:") and eid.partition(":")[2] not in bound]
    if not bound:
        return {}
    env, warnings = bindings.machines_for_routine(bound, ctx.server.machines)
    for w in warnings:                       # a broken binding must not fail SILENTLY
        log.warning("machines: %s", w)
    if util != REMOTE_UTIL and rootcheck.run_mode(ctx) != "off":
        keys = json.loads(env[bindings.MACHINE_KEYS_VAR])
        env[bindings.MACHINE_KEYS_VAR] = json.dumps(
            {name: pem for name, pem in keys.items()
             if not privilege.is_root(ctx.server, name)},
            separators=(",", ":"))
    return env


def _routine_secrets(ctx: RunContext) -> dict[str, str]:
    """This routine's own scoped store: a value there shadows a central one of the same name,
    for its runs only, and no grant is checked. A conversation or background task has a slug
    too, so the same mechanism serves them.
    """
    try:
        return secret_store.load_routine_secrets(ctx.routine.slug)
    except ValueError:
        return {}     # a dir-path routine whose name is not a slug has no scoped store


def _llm_env(ctx: RunContext) -> dict[str, str]:
    """WHERE this routine's inference goes — RSCHED_LLM (endpoint metadata + the role map) and
    RSCHED_LLM_KEYS (api keys for the ROLE endpoints only; any other key stays behind its own
    `secret:<NAME>` grant) — so a util honours a routine configured for a local model.

    NOT hedged with `hasattr`: `ServerConfig` declares its endpoint catalogs with defaults, so
    a guard here would answer `{}` for a config-shape fault instead of raising it.
    """
    models = getattr(ctx.routine, "models", None) or {}
    return routine_env.llm_env_for_routine(ctx.routine.slug, models, ctx.server)


def _decision_env(ctx: RunContext) -> dict[str, str]:
    """The decision counterpart of `_llm_env`, unhedged for the same reason: RSCHED_DECISIONS
    (catalog metadata + the role map + each endpoint's PROTOCOL) and RSCHED_DECISIONS_KEYS (keys
    for the role endpoints only).
    """
    models = getattr(ctx.routine, "models", None) or {}
    return routine_env.decision_env_for_routine(ctx.routine.slug, models, ctx.server)
