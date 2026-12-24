"""The RESERVED-UTIL gate — may this run call this util, and everything that util calls?

Two questions. Is the NAME the model typed reserved, and does the routine hold it, whole or by
verb? And the `calls:` TREE: a util's `calls:` line folds every callee's secrets, net and fs
into the caller's one jail and one env, so naming a reserved sibling there is a second door
into that channel and is gated like a direct call. It is `GrantPolicy.deny`'s answer for
`kind=util`, kept apart because it alone reads the util LIBRARY.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from rsched.utils import utils_lib
from rsched.utils.utils_header import GU_CALL_RE

from .capabilities import split_util_verb

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .grantpolicy import GrantPolicy


def deny_util(policy: GrantPolicy, action: dict) -> str | None:
    """Why this util call is refused — or None. A doc reserves a util WHOLE (a bare name) or
    VERB BY VERB (`name:verb`, the call's first positional argument); a routine holds one by
    name (every verb) or by `name:verb`. A util reserved only verb by verb is open for every
    other verb. However the name passes, the call still meets `_deny_call_tree`.
    """
    name = str(action.get("name") or "")
    if policy.admin:
        return None
    args = action.get("args") or []
    verb = str(args[0]) if args and isinstance(args[0], str) else ""
    if name in policy.gated_utils:
        if name in policy.utils:
            return _deny_call_tree(policy, name)
        scoped = {v for u in policy.utils
                  if (n := split_util_verb(u))[0] == name and (v := n[1])}
        if scoped:
            if verb in scoped:
                return _deny_call_tree(policy, name)
            miss = f"{verb!r} is not one of those" if verb else "this call names no verb"
            return (f"util {name!r} is granted to this routine only for: "
                    f"{', '.join(sorted(scoped))}. {miss}. "
                    f"{policy.request_route(f'util:{name}')}")
        perms = ", ".join(policy.gated_utils[name])
        return (f"util {name!r} is a reserved capability switched OFF for this "
                f"routine — this channel is off limits (the {perms} permission "
                f"covers its conduct). {policy.request_route(f'util:{name}')}")
    reserved = policy.gated_verbs.get(name, {})
    if verb in reserved and name not in policy.utils and f"{name}:{verb}" not in policy.utils:
        perms = ", ".join(reserved[verb])
        return (f"`{name} {verb}` acts outward and is switched OFF for this routine — the "
                f"{perms} permission covers it (reading with this util needs no permission). "
                f"{policy.request_route(f'util:{name}')}")
    return _deny_call_tree(policy, name)


def _deny_call_tree(policy: GrantPolicy, name: str) -> str | None:
    """The same gate over everything `name` reaches through `calls:`. An edge is refused for
    what it CONFERS — the callee's credentials, or a way to run it — never for merely
    existing, and the refusal names the edge.
    """
    if policy.libraries_home is None or not (policy.gated_utils or policy.gated_verbs):
        return None
    # deferred: execution imports the sandbox, which imports this package
    from rsched.execution.utils_run import util_needs

    for reached in util_needs(policy.libraries_home, name).tree:
        if reached == name or not (reached in policy.gated_utils
                                   or reached in policy.gated_verbs):
            continue
        if reached in policy.utils or any(split_util_verb(u)[0] == reached
                                          for u in policy.utils):
            continue
        confers = ("its credentials" if util_needs(policy.libraries_home, reached).secrets
                   else "a way to run it" if _execs(policy.libraries_home, name, reached)
                   else "")
        if not confers:
            continue
        perms = ", ".join(policy.gated_utils.get(reached) or sorted(
            {d for docs in policy.gated_verbs.get(reached, {}).values() for d in docs}))
        return (f"util {name!r} declares `calls: {reached}`, and {reached!r} is a "
                f"reserved capability switched OFF for this routine — the edge hands the "
                f"caller {confers}, so it is the same channel by another name (the "
                f"{perms} permission covers its conduct). "
                f"{policy.request_route(f'util:{reached}')}")
    return None


def _execs(libraries_home: Path, caller: str, callee: str) -> bool:
    """Does `caller`'s source shell out to `gu <callee>`? Declaring a sibling and running it
    are different acts.
    """
    src = utils_lib.read_util(libraries_home, caller)
    return src is not None and callee in GU_CALL_RE.findall(src)
