"""What a routine's model roles cost it on THIS instance — the questions the loaders cannot
ask, because each needs a routine's `models:` and the server's catalog together: a role naming
a model the catalog no longer serves, and a failover chain with no way out.

Offline and free: every check reads the resolved config and makes no network call. A FAILURE
DOMAIN has two independent axes, and sharing either is fatal: the endpoint's `base_url` (one
host, one outage) and the variable its key is read from (one credential, one expiry).
"""

from __future__ import annotations

from .base import MODEL_KINDS, UNCENSORED_OFF, uncensored_model
from .routine import RoutineConfig
from .server import ServerConfig, chain_names

#: A chain of one is reported as having no fallback, not as a shared domain — the two readings
#: want different fixes (add a fallback, or move one elsewhere).
_MIN_CHAIN = 2


def roles_problem(server: ServerConfig, models: dict[str, str] | None) -> str:
    """Which of `models`' names this instance cannot serve, as one line, or "". A stored name
    goes stale when the catalog is renamed underneath a file nobody edited.

    The uncensored role is included — it resolves only when a refusal is referred, so it
    stays broken longer unnoticed.
    """
    missing = [f"models.{role} {name!r}" for role, name in sorted((models or {}).items())
               if isinstance(name, str) and name not in server.models
               and not (role == "uncensored" and name == UNCENSORED_OFF)]
    if not missing:
        return ""
    verb = "is" if len(missing) == 1 else "are"
    return (f"{', '.join(missing)} {verb} not in the model catalog — the run dies resolving it "
            "(Settings → Models names what this instance serves)")


def config_problems(server: ServerConfig, cfg: RoutineConfig) -> list[str]:
    """What a routine's STANDING model roles cost it, for the routine page's problem panel —
    `[]` when every chat role names a catalog model.

    Only the CHAT roles are judged: the decision roles sit in the same `models:` map but
    resolve against the decision catalog, so measuring them against `server.models` would
    call a working decision model a run-killer.
    """
    chat = {role: name for role, name in (cfg.models or {}).items() if role in MODEL_KINDS}
    out = [line] if (line := roles_problem(server, chat)) else []
    return out + orphan_uncensored_effort(server, cfg)


def orphan_uncensored_effort(server: ServerConfig, cfg: RoutineConfig) -> list[str]:
    """`efforts.uncensored` while the role resolves to NO model — the residue a lost role
    leaves behind (a `models:` edit replaces the whole map). Judged against the instance,
    because an unset role takes the instance default and the effort then applies to it.
    """
    if "uncensored" not in cfg.efforts or uncensored_model(server, cfg.models):
        return []
    if (cfg.models or {}).get("uncensored") == UNCENSORED_OFF:
        return []
    return [("efforts.uncensored is set to "
             f"{cfg.efforts['uncensored']!r} but the uncensored role resolves to no model — "
             "this routine names none and the instance has no uncensored default, so a "
             "classifier refusal has no target to refer to and the run FAILS rather than "
             "degrading. Name a model for the role, set the fleet uncensored model, or set the "
             f"role to {UNCENSORED_OFF!r} to say the referral is deliberately off")]


def _domain(server: ServerConfig, model_name: str) -> tuple[str, str] | None:
    """The failure domain of one catalog model: its endpoint's (base_url, key_var). None when
    the model or its endpoint is not in the catalog — that is `roles_problem`'s finding.
    """
    mc = server.models.get(model_name)
    if mc is None:
        return None
    ep = server.endpoints.get(mc.endpoint)
    if ep is None:
        return None
    return (ep.base_url or f"(endpoint {ep.name})", ep.key_var or f"(kind {ep.kind})")


def _shared_domain(domains: list[tuple[str, str]]) -> str:
    """The axes EVERY member of a chain shares, worded, or "". Either one alone is fatal: all
    members behind one host die with the host, all members reading one credential die when it
    expires — two endpoint names and two URLs do not save a chain behind one key.
    """
    hosts = {url for url, _key in domains}
    keys = {key for _url, key in domains}
    shared = [f"host {next(iter(hosts))}"] if len(hosts) == 1 else []
    if len(keys) == 1:
        shared.append(f"credential {next(iter(keys))}")
    return " and ".join(shared)


def chain_problems(server: ServerConfig, models: dict[str, str] | None) -> list[str]:
    """Every failover problem in a routine's standing model roles: one line per role whose
    chain has no fallback, or whose members all share one failure domain, naming the chain
    and what it shares. A role whose name is not in the catalog is skipped (`roles_problem`).
    """
    out: list[str] = []
    for role, name in sorted((models or {}).items()):
        if not isinstance(name, str) or name not in server.models:
            continue
        chain = chain_names(server, name)
        if len(chain) < _MIN_CHAIN:
            out.append(
                f"models.{role} {name!r} has no reachable fallback — a hard provider failure or "
                "a classifier refusal on it ends the run (2026-09-14: eight routines dead at "
                "turn 0; R1492: a refusal with nowhere to go kills the subtask)")
            continue
        domains = [d for m in chain if (d := _domain(server, m)) is not None]
        if domains and (shared := _shared_domain(domains)):
            out.append(
                f"models.{role} {name!r}: all {len(chain)} chain members "
                f"({', '.join(chain)}) share ONE failure domain ({shared}) — one host outage or "
                "one credential expiry takes the whole chain out at once, which is exactly what "
                "killed eight routines at turn 0 on 2026-09-14")
    return out


def system_model_problems(server: ServerConfig) -> list[str]:
    """The same checks for the server's own fleet-wide pointers — the defaults behind every
    role a routine leaves unset. They belong to no routine, so no per-routine surface sees
    one that is unresolvable or single-domain. An UNSET pointer is not a problem.
    """
    # getattr: callers hand in stand-ins carrying only the fields their own question needs
    if not getattr(server, "models", None):
        return []
    out: list[str] = []
    for field, who in (("system_model", "every routine that names no model of its own"),
                       ("system_tool_call_model",
                        "every routine that names no `tool_call` model of its own"),
                       ("system_uncensored_model",
                        "every routine that names no `uncensored` model of its own")):
        name = getattr(server, field, "")
        if not name:
            continue
        if name not in server.models:
            out.append(f"{field} {name!r} is not in the model catalog — {who} dies resolving it")
            continue
        # `chain_problems` words a line as `models.<role>`, where a routine's roles live; the
        # server's own pointer is not one of those
        out.extend(line.replace(f"models.{field}", field, 1)
                   for line in chain_problems(server, {field: name}))
    return out
