"""The `util` action: one call into the global util library, and the catalog's own verbs.

`list`, `show` and `search` are answered here before the library is consulted — discovery,
never an execution to count or gate. Any other name runs the library util in the run's jail,
with the environment `exec_env` resolves and its model spend booked (`utilspend`); a failed
call's observation teaches the correct call and the repair route. The call-time secret gate
has already run (`route.py`).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from rsched.core.ids import is_slug
from rsched.engine.asks import exposure
from rsched.engine.loop.control import cancelled_for_turn
from rsched.engine.loop.run_context import RunContext, work_dir
from rsched.engine.observations.capture import command_output
from rsched.engine.observations.truncation import truncate
from rsched.execution import utils_run
from rsched.sandbox import sandbox
from rsched.sandbox.jailnotes import jail_notes
from rsched.utils import catalog, library
from rsched.utils.header import USAGE_ERROR_EXIT

from .callend import ended_by_a_person, ended_by_the_floor, note_if_killed
from .diagnosis import could_be_util
from .exec_env import extra_secrets, unbound_connection_request
from .scriptcall import script_home
from .utilspend import run_and_book


def do_util(action: dict, ctx: RunContext) -> dict:
    """The observation of one `util` action: a catalog verb's listing, a missing util's
    alternatives, or the call's exit, output and whatever its ending needs said.
    """
    name = action["name"]
    args = [str(a) for a in (action.get("args") or [])]
    home = ctx.server.libraries_home
    if (verb := _CATALOG_VERBS.get(name)) is not None:
        return verb(home, args)
    if not library.exists(home, name):
        # A schema-valid FIELD SHIFT (`name: "300"`) is not a util and must not mint a Stats row.
        if could_be_util(name):
            ctx.count_util(name, "missing")
        obs = {"kind": "util", "name": name, "missing": True,
               "available": [u["name"] for u in catalog.list_utils(home)]}
        # the name may be a ROUTINE-LOCAL script: hand back the exact `script` call, args included
        if script_home(ctx, name) is not None:
            obs.update(script_match=True, args=args)
        return obs
    # A declared secret the routine may not see is WITHHELD from the child env rather than
    # blocking the call — an optional (`?`) one, or a REQUIRED one the user DECLINED (a decline
    # protects the credential, not the util). The observation says what was lost.
    withheld = exposure.withheld_for_util(ctx, name)
    # One policy object for the jail AND the dead-root note, so the two cannot disagree.
    policy = sandbox.policy_for_ctx(ctx)
    code, out, err = run_and_book(
        ctx, utils_run.run_util, extra_secrets=extra_secrets(ctx, name), home=home, name=name,
        args=args, timeout=int(action.get("timeout_s") or utils_run.UTIL_DEFAULT_TIMEOUT_S),
        policy=policy,
        withhold_secrets=withheld.names, cwd=work_dir(ctx), aborted=ctx.aborted,
        cancelled=cancelled_for_turn(ctx))
    killed = note_if_killed(ctx, "util", name, code)
    ended = ended_by_a_person(ctx, code) or ended_by_the_floor(ctx, "util", name, code)
    notes = jail_notes(policy, out, err, code, net=utils_run.net_for(home, name))
    refused = "jail_refused" in notes
    # Per-util reliability telemetry; a call a person or the disk floor ended, or the jail
    # refused, says nothing about the util.
    if ended is None and not refused:
        ctx.count_util(name, "ok" if code == 0
                       else ("usage_error" if code == USAGE_ERROR_EXIT else "error"))
    obs = {"kind": "util", "name": name, "args": args, "exit": code,
           **command_output(ctx, name, out, err, code), **withheld.note(ctx), **killed,
           **exposure.withheld_verb_scoped(ctx, name, args),
           **notes}
    if ended is not None:
        obs[ended] = True   # not a failure, so no repair route
    elif code != 0 and not refused and "machine_effects_unknown" not in obs:
        # A failed call teaches the correct one — and the repair path, so a broken util is
        # fixed or escalated instead of silently worked around. Except where the machine was
        # lost mid-call: there the call may have DONE its work, and a hint to repair and try
        # again is the opposite of what that note says.
        entry = next((u for u in catalog.list_utils(home) if u["name"] == name), None)
        if entry and entry.get("usage"):
            obs["usage"] = entry["usage"]
        obs["hint"] = _failure_hint(ctx, name)
    return obs


def _failure_hint(ctx: RunContext, name: str) -> str:
    """What a failed call is told: the call shape, then how a broken util gets repaired — in
    place with util authoring, escalated without. A missing CONNECTION binding outranks both:
    the util is ungranted, not broken.
    """
    if ctx.grants is None or ctx.grants.allows_kind("write_util"):
        repair = (f'If the inputs were right, the util itself may be broken — read it with '
                  f'{{"kind": "util", "name": "show", "args": ["{name}"]}}, fix it, and '
                  f'write_util the corrected script (selftest-gated; the fix benefits every '
                  f'routine). If the environment lacks something no script can install '
                  f'(system packages, hardware), file a deferred ask_user so the operator '
                  f'sees it.')
    else:
        repair = (f'If the inputs were right, the util itself may be broken — read it with '
                  f'{{"kind": "util", "name": "show", "args": ["{name}"]}} to confirm, then '
                  f'file a deferred ask_user naming the util, the failing call, and the '
                  f'error (this routine holds no util-authoring permission, so it cannot '
                  f'revise utils itself). Never silently work around a broken util.')
    return (
        unbound_connection_request(ctx, name)
        + f'call shape: every argument goes in `args` as a JSON array of strings, e.g. '
        f'{{"say": "…", "kind": "util", "name": "{name}", "args": ["<argument>", "--json"]}}. '
        + repair)


def _list(home: Path, args: list[str]) -> dict:
    """`list` — the catalog, derived live. With a util name in args, ONLY that util's entry:
    the full catalog is already in CAPABILITIES.
    """
    target = next((a for a in args if not a.startswith("-")), "")
    if not target or target == "all":
        return {"kind": "util", "name": "list", "listing": catalog.catalog_text(home)}
    entry = next((u for u in catalog.list_utils(home) if u["name"] == target), None)
    if entry is None:
        return {"kind": "util", "name": "list", "target": target, "missing": True,
                "available": [u["name"] for u in catalog.list_utils(home)]}
    # the WHOLE usage block: a verb-dispatched util's first line names one verb only
    lines = catalog.entry_lines(entry, full_usage=True)
    if entry.get("tags"):
        lines.append(f"    tags: {', '.join(entry['tags'])}")
    if entry.get("secrets"):
        lines.append(f"    secrets: {', '.join(entry['secrets'])}")
    return {"kind": "util", "name": "list", "target": target, "listing": "\n".join(lines)}


def _show(home: Path, args: list[str]) -> dict:
    """`show` — a util's SOURCE, the read `write_util`'s repair needs. Repairing a big util
    needs the COMPLETE source: `--full` returns everything, `--range FIRST LAST` pages by
    1-based inclusive line numbers, and the default elides the middle and says so.
    """
    target = str(args[0]) if args else ""
    source = library.read_util(home, target) if target and is_slug(target) else None
    if source is None:
        return {"kind": "util", "name": "show", "target": target, "missing": True,
                "available": [u["name"] for u in catalog.list_utils(home)]}
    flags = [str(a) for a in args[1:]]
    if "--full" in flags:
        return {"kind": "util", "name": "show", "target": target, "source": source,
                "truncated": False}
    if "--range" in flags:
        i = flags.index("--range")
        try:
            lo, hi = int(flags[i + 1]), int(flags[i + 2])
        except (IndexError, ValueError):
            return {"kind": "util", "name": "show", "target": target,
                    "source": "[bad --range] usage: show <name> --range FIRST LAST "
                              "(1-based line numbers, inclusive)", "truncated": False}
        src_lines = source.splitlines()
        lo = max(lo, 1)
        window = "\n".join(src_lines[lo - 1:hi])
        return {"kind": "util", "name": "show", "target": target,
                "source": f"[lines {lo}-{min(hi, len(src_lines))} of {len(src_lines)}]\n"
                          + window,
                "truncated": lo > 1 or hi < len(src_lines)}
    content, truncated = truncate(source, cap=24_000)
    obs = {"kind": "util", "name": "show", "target": target, "source": content,
           "truncated": truncated}
    if truncated:
        obs["hint"] = (f'the middle is elided — re-run with "args": ["{target}", "--full"] '
                       f'for the complete source, or ["{target}", "--range", "FIRST", '
                       f'"LAST"] for a line window')
    return obs


def _search(home: Path, args: list[str]) -> dict:
    """`search` — keyword discovery over the live catalog."""
    query = " ".join(args).strip()
    if not query:
        return {"kind": "util", "name": "search", "query": "",
                "listing": 'search needs keywords — e.g. {"kind": "util", "name": '
                           '"search", "args": ["send", "email"]}. The full catalog is '
                           "always in your CAPABILITIES section."}
    return {"kind": "util", "name": "search", "query": query,
            "listing": catalog.search_listing(home, query)}


#: The catalog's own verbs — one answer per name in `core.actionkinds.PSEUDO_UTILS`.
_CATALOG_VERBS: dict[str, Callable[[Path, list[str]], dict]] = {
    "list": _list, "show": _show, "search": _search}
