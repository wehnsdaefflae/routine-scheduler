"""The `script` action: one of the routine's OWN `scripts/<name>.py` helpers, run in its jail.

Declared-only secrets — only header-declared AND granted names reach the env, transitively over
the `calls:` utils — the recipe's fs jail, and `gu` on PATH only for a script that declares
calls. A script runs from the home it was found in: its working directory, its venv, what
`Path(__file__).parent.parent` names. The call-time secret gate has already run (`route.py`).
"""

from __future__ import annotations

from pathlib import Path

from rsched.engine.asks import exposure
from rsched.engine.loop.control import cancelled_for_turn
from rsched.engine.loop.run_context import RunContext, work_dir
from rsched.engine.observations.capture import command_output
from rsched.execution import childenv, scriptenv, scripts
from rsched.permissions.reach import routine_root
from rsched.sandbox import sandbox
from rsched.sandbox.jailnotes import jail_notes
from rsched.secrets import store as secret_store

from .callend import ended_by_a_person, ended_by_the_floor, note_if_killed
from .exec_env import extra_secrets


def script_home(ctx: RunContext, name: str) -> Path | None:
    """The dir whose `scripts/<name>.py` a `script` action runs (or None): the OPEN job's
    workspace, the run's own dir, then a CHILD's routine.
    """
    for home in _script_homes(ctx):
        if scripts.exists(home, name):
            return home
    return None


def _script_homes(ctx: RunContext) -> list[Path]:
    # a child's own dir is a workspace with no scripts/, and it holds no `shell` to test with
    return list(dict.fromkeys((work_dir(ctx), ctx.routine.dir, routine_root(ctx))))


def available_scripts(ctx: RunContext) -> list[str]:
    """Every script a `script` action could reach right now, by name."""
    return list(dict.fromkeys(s["name"] for h in _script_homes(ctx)
                              for s in scripts.list_scripts(h)))


def do_script(action: dict, ctx: RunContext) -> dict:
    """The observation of one `script` action: a missing script's alternatives, a header the
    engine cannot honour, or the run's exit and output — truncated and spilled as a util's is.
    """
    name = str(action.get("name") or "")
    args = [str(a) for a in action.get("args") or []]
    home = script_home(ctx, name)
    if home is None:
        return {"kind": "script", "name": name, "missing": True,
                "available": available_scripts(ctx)}
    if bad := scripts.misdeclared(home, name):
        return {"kind": "script", "name": name, "error":
                f"declaration in the wrong place: {', '.join(bad)} — these are engine header "
                "keys, but this script declares them inside the PEP 723 `# /// script` block, "
                "which the engine never reads (the script would run with NO secrets and NO "
                "network). Move them into the module DOCSTRING as header lines, exactly the "
                "util model — e.g.\n    secrets: FTP_SOURCES\n    net: outbound\n— then rerun."}
    if bad := scripts.call_problems(home, name, ctx.server.libraries_home):
        return {"kind": "script", "name": name, "error":
                "; ".join(bad) + ". A script reaches the util library ONLY through its "
                "docstring `calls:` line: that declaration is what folds each util's "
                "secrets and network into the shared jail, so an undeclared or unknown "
                "sibling would run without them. Fix the header — e.g.\n"
                "    calls: gmail, ftp\n— then rerun."}
    declared, net, optional = scripts.needs(home, name, ctx.server.libraries_home)
    # Only a GRANTED name of the store is injected; `withheld` reports what was lost.
    withheld = exposure.withheld_for_call(ctx, declared, optional)
    env_secrets = {k: v for k, v in childenv.daemon_only(declared).items()
                   if k not in withheld.names}
    env_secrets |= {k: v for k, v in secret_store.load_secrets().items()
                    if k in declared and exposure.secret_state(ctx, k) == "granted"}
    env_secrets |= {k: v for k, v in extra_secrets(ctx).items() if k in declared}
    policy = sandbox.policy_for_ctx(ctx)   # the jail AND the dead-root note
    code, out, err = scripts.run_script(
        home, name, args,
        timeout=int(action.get("timeout_s") or scripts.SCRIPT_TIMEOUT_S),
        policy=policy, libraries_home=ctx.server.libraries_home,
        env_secrets=env_secrets, aborted=ctx.aborted,
        cancelled=cancelled_for_turn(ctx), seal_dir=ctx.routine.dir)
    killed = note_if_killed(ctx, "script", name, code)
    obs = {"kind": "script", "name": name, "args": args, "exit": code, **killed,
           **command_output(ctx, f"script-{name}", out, err, code),
           **withheld.note(ctx),
           **jail_notes(policy, out, err, code, net=net,
                        engine_api=scriptenv.uses_api(home, name))}
    if ended := (ended_by_a_person(ctx, code)
                 or ended_by_the_floor(ctx, "script", name, code)):
        obs[ended] = True
    elif code != 0 and "jail_refused" not in obs and (usage := scripts.usage(home, name)):
        obs["usage"] = usage    # its DECLARED call form, as a failed util carries its own
    return obs
