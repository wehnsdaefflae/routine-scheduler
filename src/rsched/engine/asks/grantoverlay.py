"""The run's GRANT OVERLAY: what a person allowed or denied for THIS run, over the config's grants.

An access request (`ask_user` with `request:`) is answered with allow/deny × now/forever, plus
`allow once` for `entities.ONCE_CLASSES`. A decision seeds the overlay on the RunContext and the
policy and schema are rebuilt for the very next turn. The overlay is saved to the run's OWN dir at
every change, so a resumed leg keeps it, a new run starts empty and a child never shares it.
CONFIG is never written here: the web persists a forever-decision at the click.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from rsched.core.paths import atomic_write_json, expand, read_json, within
from rsched.engine.actions.kindsurface import effective_kinds, schema_for_kinds
from rsched.engine.reminders import layer as reminder_layer
from rsched.permissions import entities
from rsched.permissions.capabilities import split_util_verb
from rsched.permissions.grantpolicy import is_runs_path
from rsched.utils import calltree

OVERLAY_FILE = "grants-now.json"

DECISIONS = ("allow_now", "allow_once", "allow_forever", "deny_now", "deny_forever")

# What each decision means for the run — one vocabulary for the observation, the deferred
# digest and the web's answer `text`.
DECISION_PHRASES = {
    "allow_now": "allowed for THIS RUN — usable now and for the rest of the run "
                 "(every later reply of a conversation included); a new run re-asks",
    "allow_once": "allowed for ONE action only — your next matching action spends it, "
                  "then the engine revokes it; request again if you need another use. "
                  "For an fs root, ANY util call counts as the matching action (the "
                  "sandbox mounts granted roots wholesale), so do the file work first",
    "allow_forever": "allowed permanently — recorded in the routine's config (and usable "
                     "now). A util grant enables the NAMED util only: its permission "
                     "doc activates for conduct, but sibling utils and tag classes stay "
                     "off, each requestable separately",
    "deny_now": "declined for this run — work without it and do not re-request it now",
    "deny_forever": "declined permanently — never request it again (the routine page can "
                    "revisit this)",
}


def save(ctx) -> None:
    """Write the overlay as it stands now (a spent once-grant is already gone from it)."""
    atomic_write_json(ctx.run_dir / OVERLAY_FILE, {
        "granted": sorted(ctx.granted_now),
        "denied": sorted(ctx.denied_now),
        "once": sorted(ctx.granted_once),
        "args": dict(ctx.grant_args),
    })


def restore(ctx) -> None:
    """Fold a saved overlay back into the run context; a fresh run has none and keeps empty."""
    saved = read_json(ctx.run_dir / OVERLAY_FILE, None)
    if not isinstance(saved, dict):
        return
    ctx.granted_now |= {str(e) for e in saved.get("granted") or []}
    ctx.denied_now |= {str(e) for e in saved.get("denied") or []}
    ctx.granted_once |= {str(e) for e in saved.get("once") or []} & ctx.granted_now
    ctx.grant_args.update({str(k): str(v) for k, v in (saved.get("args") or {}).items()})


def rebuild_policy(loop) -> None:
    """Fold the run's decisions over the CONFIG-derived base policy, save them, and re-project
    the schema. Always base+overlay, never stacked: the one seam every overlay change crosses.
    """
    ctx = loop.ctx
    loop.grants = ctx.grants = loop.base_grants.with_overlay(ctx.granted_now,
                                                             ctx.denied_now)
    save(ctx)
    reminder_layer.refresh(loop)   # a reminders:* grant raises the level the store was read at
    if loop._finish_reserved:
        # the reserved finish turn keeps its finish-only grammar (the policy still updates)
        return
    loop.action_schema = schema_for_kinds(
        effective_kinds(loop.allowed_tools, ctx.grants),
        reminders=bool(ctx.grants and ctx.grants.reminders_on))


def _seed(ctx, eid: str, decision: str, *, account: str = "") -> None:
    """One decision, one entity, into the run overlay. `allow_once` on a class that cannot be
    granted once is skipped: it fails CLOSED, never widened to allow_now.
    """
    if decision in ("allow_now", "allow_once", "allow_forever"):
        if decision == "allow_once":
            if eid.partition(":")[0] not in entities.ONCE_CLASSES:
                return
            ctx.granted_once.add(eid)
        ctx.granted_now.add(eid)
        ctx.denied_now.discard(eid)
        if account and eid.startswith("connection:"):
            ctx.grant_args[eid] = account
    else:
        ctx.denied_now.add(eid)
        ctx.granted_now.discard(eid)
        ctx.granted_once.discard(eid)


def apply_decision(loop, ids: list[str], decision: str, *, account: str = "") -> str:
    """Seed the run overlay with one decision over `ids`, rebuild the policy, return the
    decision's phrase.
    """
    for eid in ids:
        _seed(loop.ctx, eid, decision, account=account)
    rebuild_policy(loop)
    return DECISION_PHRASES[decision]


def observation_text(ids: list[str], decision: str) -> str:
    return f"{', '.join(ids)}: {DECISION_PHRASES[decision]}."


# Observation keys meaning the call did NOT execute the granted thing (gate refusal or
# bounced back); a once-grant survives them — spent by USE, not by attempt.
_UNDISPATCHED_KEYS = ("declined", "declined_secrets", "pending_secrets",
                      "unknown_target", "self_target", "target_unreachable",
                      "bad_fire_at", "error", "missing")


def _used_util(name: str, action: dict, _ctx) -> bool:
    bare, verb = split_util_verb(name)
    args = action.get("args") or []
    return (action.get("kind") == "util" and str(action.get("name") or "") == bare
            and (not verb or bool(args and args[0] == verb)))


def _received_secret(name: str, action: dict, ctx) -> bool:
    """Only a util DECLARING the variable, its `calls:` tree included, is handed it."""
    if action.get("kind") != "util":
        return False
    util = str(action.get("name") or "")
    return name in calltree.util_needs(ctx.server.libraries_home, util).secrets


def _read_another_run(_name: str, action: dict, ctx) -> bool:
    own = f"runs/{ctx.run_ts}/"
    return action.get("kind") in ("read_file", "view_image") and any(
        is_runs_path(p) and not p.removeprefix("./").startswith(own)
        for p in _paths(action))


#: Every kind that acts on a path of its own, `src`/`dst` being `move`'s two.
_FILE_KINDS = frozenset({"read_file", "view_image", "write_file", "edit_file", "delete", "move",
                         "mkdir"})


def _paths(action: dict) -> list[str]:
    """Every path a file action names."""
    named = [action.get("path"), action.get("src"), action.get("dst"),
             *(action.get("paths") or [])]
    return [str(p) for p in named if p]


def _reached_root(root: str, action: dict, ctx) -> bool:
    """A granted root is RECEIVED by any util call (the sandbox mounts granted roots wholesale)
    and by a file action under it (write implies read).
    """
    if action.get("kind") == "util":
        return True
    if action.get("kind") not in _FILE_KINDS:
        return False
    # an absolute path stands as it is; a relative one is the routine's own
    return any(within(Path(root), ctx.routine.dir / expand(p)) for p in _paths(action))


#: entity class -> does this dispatched action USE the once-granted entity of that name? One
#: entry per `entities.ONCE_CLASSES` member; for a secret or a root, which a subprocess uses out
#: of the engine's sight, USE is the coarser "the action that RECEIVES it".
_USES: dict[str, Callable[[str, dict, object], bool]] = {
    "action": lambda name, action, _ctx: action.get("kind") == name,
    "util": _used_util,
    "secret": _received_secret,
    "fs-read": _reached_root,
    "fs-write": _reached_root,
    "runs": _read_another_run,
}


def _once_match(eid: str, action: dict, ctx) -> bool:
    cls, _, name = eid.partition(":")
    return cls in _USES and _USES[cls](name, action, ctx)


def consume_once_grants(loop, action: dict, obs: dict) -> set[str]:
    """Spend `allow once` grants: the FIRST dispatched matching action revokes the grant
    at this boundary and rebuilds the policy. A gate refusal (_UNDISPATCHED_KEYS) leaves it
    armed. Returns the spent ids for `spent_notice`.
    """
    ctx = loop.ctx
    if not ctx.granted_once or any(obs.get(k) for k in _UNDISPATCHED_KEYS):
        return set()
    spent = {eid for eid in ctx.granted_once if _once_match(eid, action, ctx)}
    if spent:
        ctx.granted_once -= spent
        ctx.granted_now -= spent
        rebuild_policy(loop)
    return spent


def spent_notice(spent: set[str], action: dict) -> str:
    """The engine line appended to the consuming action's observation, so the revocation is
    learned where it happens. It NAMES the consumer: an unrelated util call can spend an fs
    once-grant.
    """
    kind = str(action.get("kind") or "")
    what = f"util {action.get('name')!r} call" if kind == "util" else f"{kind} action"
    note = ""
    if kind == "util" and any(e.startswith(("fs-read:", "fs-write:")) for e in spent):
        note = (" An fs once-grant is received by ANY util invocation — to spend it on "
                "file work, do the file actions BEFORE unrelated util calls.")
    return (f"\n[ONCE-GRANT SPENT: {', '.join(sorted(spent))} — consumed by this {what}; "
            f"the grant is now revoked. Request it again if you need another use.{note}]")


def apply_deferred_decisions(loop, deferred_qa: list[dict]) -> None:
    """Access-request decisions on DEFERRED asks, consumed at run BOOT, before the prompt is
    composed, and at the live turn boundary, so "usable now" holds for the next action. An
    'allow now' grants exactly the run that consumes it.
    """
    ctx = loop.ctx
    touched = False
    for pair in deferred_qa:
        ids, decision = pair.get("request") or [], pair.get("decision") or ""
        if not ids or decision not in DECISIONS:
            continue
        for eid in ids:
            _seed(ctx, eid, decision, account=str(pair.get("account") or ""))
        touched = True
    if touched:
        rebuild_policy(loop)
