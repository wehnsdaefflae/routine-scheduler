"""The `shell` action: ONE ad-hoc command through `bash -c` inside the run's jail — the escape
hatch, gated by the `shell` capability.

The command is handed NO store secret, so no call-time secret gate applies. It is the one
handler whose ARGUMENT is a command line, so two records are kept at this seam: the copy of the
command that reaches the observation is screened of every credential this instance stores (what
RUNS is what the run wrote), and a command that wrote inside the granted write roots is marked,
because no file-action gate saw what it wrote (`shellwrite.py`).
"""

from __future__ import annotations

from rsched.core import scratch
from rsched.core.paths import expand
from rsched.engine.loop.control import cancelled_for_turn
from rsched.engine.loop.run_context import RunContext, work_dir
from rsched.engine.observations.capture import command_output
from rsched.execution import shellrun
from rsched.redaction import commandscreen
from rsched.sandbox import sandbox
from rsched.sandbox.jailnotes import jail_notes

from . import shellwrite
from .callend import ended_by_the_floor, note_if_killed


def do_shell(action: dict, ctx: RunContext) -> dict:
    """The observation of one `shell` action: exit, output (truncated and spilled as a util's
    is) and how the call ended.

    No advisory tail, unlike `util`'s: a non-zero exit here is usually the ANSWER (`grep -q`,
    `test -f`, a failing suite), not a mistake to correct. Nothing refuses a write; the granted
    write roots are walked either side of the command, so `ungated_write` says what changed
    rather than what the command's text looked like. A credential the instance does NOT hold is
    matched by no screen and stays verbatim in the record.
    """
    command = str(action.get("command") or "")
    cwd = work_dir(ctx)
    if raw := str(action.get("path") or "").strip():
        candidate = expand(raw)
        cwd = candidate if candidate.is_absolute() else (work_dir(ctx) / candidate)
    policy = sandbox.policy_for_ctx(ctx)   # the jail AND the dead-root note
    # What the writable trees held, less this run's own record — the engine writes that on
    # every turn and a backgrounded command spans turns — and less its scratch (`shellwrite.py`).
    unseen = tuple(p for p in (ctx.run_dir, scratch.current()) if p is not None)
    before = shellwrite.scan(policy, skip=unseen)
    result = shellrun.run_shell(
        command, policy=policy, libraries_home=ctx.server.libraries_home, cwd=cwd,
        timeout=int(action.get("timeout_s") or shellrun.SHELL_DEFAULT_TIMEOUT_S),
        aborted=ctx.aborted, cancelled=cancelled_for_turn(ctx))
    after = shellwrite.scan(policy, skip=unseen)
    out, err, code = result["stdout"], result["stderr"], int(result["exit"])
    recorded = commandscreen.screened(command)
    killed = note_if_killed(ctx, "shell", recorded[:60], code)
    obs = {"kind": "shell", "command": recorded, "exit": code,
           **command_output(ctx, "shell", out, err, code),
           **killed, **jail_notes(policy, out, err, code)}
    obs["truncated"] = obs["truncated"] or result["truncated"]
    if shellwrite.wrote(before, after):
        # no gate saw this write, so the record (and one health event) is all there is
        obs["ungated_write"] = True
        shellwrite.record_ungated_write(ctx, recorded, before, after)
    if str(cwd) != str(work_dir(ctx)):
        obs["cwd"] = str(cwd)
    if result["timed_out"]:
        obs["timed_out"] = True
    if result["aborted"]:
        obs["aborted"] = True
    if result.get("cancelled"):
        obs["cancelled"] = True
    if ended := ended_by_the_floor(ctx, "shell", recorded[:60], code):
        obs[ended] = True
    return obs
