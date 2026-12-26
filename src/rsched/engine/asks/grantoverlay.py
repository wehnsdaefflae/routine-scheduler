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

from rsched.core.paths import atomic_write_json, read_json, resolve_rel
from rsched.engine.actions import thenscript
from rsched.engine.actions.kindsurface import effective_kinds, schema_for_kinds
from rsched.engine.loop.run_context import work_dir
from rsched.engine.reminders import layer as reminder_layer
from rsched.execution import scripts
from rsched.permissions import entities
from rsched.permissions.capabilities import split_util_verb
from rsched.permissions.grantpolicy import is_recipe_path, is_runs_path
from rsched.utils import calltree

OVERLAY_FILE = "grants-now.json"

DECISIONS = ("allow_now", "allow_once", "allow_forever", "deny_now", "deny_forever")

# What each decision means for the run — one vocabulary for the observation, the deferred
# digest and the web's answer `text`.
DECISION_PHRASES = {
    "allow_now": "allowed for THIS RUN — usable now and for the rest of the run "
                 "(every later reply of a conversation included); a new run re-asks",
    "allow_once": "allowed for ONE action only — the next one that uses it spends it, then "
                  "the engine revokes it; request again for another use. A secret goes with "
                  "the next util or script declaring it. A folder, other runs or the recipe "
                  "also go with ANY util, script or shell command, so do that work in one "
                  "command, or first",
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
                      "bad_fire_at", "error", "missing", "pending_approval")


#: The kinds that run a command in the run's jail. What the jail mounts reaches every one of
#: them out of the engine's sight, so each RECEIVES a granted root, the opened run directories
#: and an unlocked recipe.
_JAILED_KINDS = frozenset({"util", "script", "shell"})
#: What the observation of an action carries only when it did its work. One that is refused later
#: than the gates — a lint, a selftest, a caller in the way — changed nothing and used nothing.
_DONE_KEYS = {"write_util": "selftest_ok", "write_rule": "written", "remove_util": "removed",
              "detach": "taskid"}


def _used_action(name: str, action: dict, obs: dict, ctx) -> bool:
    """`action:<name>` — for most names the kind itself. Two are no kind of their own:
    `revise_util` is a `write_util` of a util that existed, and `write_recipe` is a file action
    on the recipe, or any jailed command, which the unlocked recipe is mounted writable for.
    """
    kind = action.get("kind")
    if name in ("write_util", "revise_util"):
        return (kind == "write_util" and bool(obs.get(_DONE_KEYS["write_util"]))
                and obs.get("created") is (name == "write_util"))
    if name == "write_recipe":
        return kind in _JAILED_KINDS or (
            kind in _WRITE_KINDS and any(_in_recipe(p, ctx) for p in _paths(action)))
    return kind == name and (name not in _DONE_KEYS or bool(obs.get(_DONE_KEYS[name])))


def _in_recipe(path: str, ctx) -> bool:
    """Is an action's path, as the file handlers resolve it, part of the routine's recipe?"""
    home = ctx.routine.dir.resolve()
    at = _landed(path, home, ctx)
    return at is not None and is_recipe_path(str(at.relative_to(home)))


def _landed(path: str, root: Path, ctx) -> Path | None:
    """Where an action's path lands when that is under `root`, else None. Resolved as the file
    handlers do: a relative path is the working directory's, or `root`'s where only that holds it.
    """
    try:
        at = resolve_rel(work_dir(ctx), path, [root], prefer_existing=True)
    except PermissionError:
        return None
    return at if at.is_relative_to(root.resolve()) else None


def _used_util(name: str, action: dict, _obs: dict, _ctx) -> bool:
    bare, verb = split_util_verb(name)
    args = action.get("args") or []
    return (action.get("kind") == "util" and str(action.get("name") or "") == bare
            and (not verb or bool(args and args[0] == verb)))


def _received_secret(name: str, action: dict, _obs: dict, ctx) -> bool:
    """Only a util or script DECLARING the variable, its `calls:` tree included, is handed it."""
    # deferred: scriptcall reaches this module through its environment and the asks behind it
    from rsched.engine.actions.scriptcall import script_home

    called = str(action.get("name") or "")
    libraries = ctx.server.libraries_home
    if action.get("kind") == "util":
        return name in calltree.util_needs(libraries, called).secrets
    if action.get("kind") == "script" and (home := script_home(ctx, called)) is not None:
        return name in scripts.needs(home, called, libraries)[0]
    return False


def _reached_another_run(_name: str, action: dict, _obs: dict, ctx) -> bool:
    """A read of another run's tree, or any jailed command: the jail opens the permitted run
    directories to every one of them.
    """
    if action.get("kind") in _JAILED_KINDS:
        return True
    if action.get("kind") not in ("read_file", "view_image"):
        return False
    home = ctx.routine.dir.resolve()
    landed = [str(at.relative_to(home)) for p in _paths(action)
              if (at := _landed(p, home, ctx)) is not None]
    return any(is_runs_path(rel) and not rel.startswith(f"runs/{ctx.run_ts}/") for rel in landed)


#: The file kinds that change what is at a path of their own, `src`/`dst` being `move`'s two.
_WRITE_KINDS = frozenset({"write_file", "edit_file", "delete", "move", "mkdir"})
_FILE_KINDS = _WRITE_KINDS | {"read_file", "view_image"}


def _paths(action: dict) -> list[str]:
    """Every path a file action names."""
    named = [action.get("path"), action.get("src"), action.get("dst"),
             *(action.get("paths") or [])]
    return [str(p) for p in named if p]


def _reached_root(root: str, action: dict, _obs: dict, ctx) -> bool:
    """A granted root is RECEIVED by any jailed command (the sandbox mounts granted roots
    wholesale) and by a file action under it (write implies read).
    """
    if action.get("kind") in _JAILED_KINDS:
        return True
    if action.get("kind") not in _FILE_KINDS:
        return False
    return any(_landed(p, Path(root), ctx) is not None for p in _paths(action))


#: entity class -> does this dispatched action, with what it reported, USE the once-granted
#: entity of that name? One entry per `entities.ONCE_CLASSES` member; for what a subprocess uses
#: out of the engine's sight, USE is the coarser "the action that RECEIVES it".
_USES: dict[str, Callable[[str, dict, dict, object], bool]] = {
    "action": _used_action,
    "util": _used_util,
    "secret": _received_secret,
    "fs-read": _reached_root,
    "fs-write": _reached_root,
    "runs": _reached_another_run,
}


def _once_match(eid: str, action: dict, ctx, obs: dict | None = None) -> bool:
    cls, _, name = eid.partition(":")
    return cls in _USES and _USES[cls](name, action, obs or {}, ctx)


def _dispatched(action: dict, obs: dict) -> list[tuple[dict, dict]]:
    """The calls one turn really made, each with its own observation: the action and the script
    riding it, less any a gate refused or its handler bounced.
    """
    calls = [(action, obs)]
    if (script := thenscript.riding(action)) and isinstance(rode := obs.get(thenscript.FIELD),
                                                            dict):
        calls.append((script, rode))
    return [(a, o) for a, o in calls if not any(o.get(k) for k in _UNDISPATCHED_KEYS)]


def consume_once_grants(loop, action: dict, obs: dict) -> set[str]:
    """Spend `allow once` grants: the FIRST dispatched matching action revokes the grant
    at this boundary and rebuilds the policy. A gate refusal (_UNDISPATCHED_KEYS) leaves it
    armed. Returns the spent ids for `spent_notice`.
    """
    ctx = loop.ctx
    if not ctx.granted_once:
        return set()
    calls = _dispatched(action, obs)
    spent = {eid for eid in ctx.granted_once
             if any(_once_match(eid, a, ctx, o) for a, o in calls)}
    if spent:
        ctx.granted_once -= spent
        ctx.granted_now -= spent
        rebuild_policy(loop)
    return spent


def spent_notice(loop, spent: set[str], action: dict, obs: dict) -> str:
    """The engine line appended to the consuming action's observation, so the revocation is
    learned where it happens. It NAMES the consumer, which may be the script riding the action.
    """
    used = [a for a, o in _dispatched(action, obs)
            if any(_once_match(eid, a, loop.ctx, o) for eid in spent)]
    note = ""
    if any(a.get("kind") in _JAILED_KINDS for a in used) and any(map(_opened_to_all, spent)):
        note = (" A folder, other runs and the recipe are open to every command, so the next one "
                "ends the grant whether or not it used it.")
    return (f"\n[ONCE-GRANT SPENT: {', '.join(sorted(spent))} — consumed by this "
            f"{' and '.join(map(_named, used))}; the grant is now revoked. Request it again if "
            f"you need another use.{note}]")


def _named(action: dict) -> str:
    """One consuming action in the notice's words."""
    kind = str(action.get("kind") or "")
    if kind in ("util", "script"):
        return f"{kind} {action.get('name')!r} call"
    return "shell command" if kind == "shell" else f"{kind} action"


def _opened_to_all(eid: str) -> bool:
    """Is this grant one the jail opens to every command?"""
    return eid == "action:write_recipe" or eid.startswith(("fs-read:", "fs-write:", "runs:"))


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
