"""Observations of child runs in every mode, of detached tasks, and of the kinds that watch or
stop them (`children`, `kill`, `wait`).

A child has its own directory, budget and context and hands work back through its own
`artifacts/`; the wording says so where a parent would otherwise assume a shared workspace.
"""

from __future__ import annotations

from rsched.engine.background import background_status
from rsched.engine.children import child
from rsched.engine.children.subsalvage import STATE as ORPHANED
from rsched.runs import handback


def child_started(obs: dict) -> str:
    """A `child` start. The MODE chooses the wording: what differs is what the caller does next."""
    if obs.get("rejected"):
        return f"OBSERVATION (child REJECTED): {obs['reason']}"
    note = f" [{obs['note']}]" if obs.get("note") else ""
    if str(obs.get("mode") or "") == "sequential":
        return (f"OBSERVATION (child, sequential): child run {obs['n']} "
                f"{obs.get('label')!r} started (workflow {obs.get('workflow')}){note} — it "
                "runs in the BACKGROUND. To keep the order, `wait` for it "
                f"(n={obs['n']}) before starting the next one and fold its result into that "
                "brief; the wait yields if the user writes; you are notified when it "
                "finishes. Or do other work meanwhile.")
    return (f"OBSERVATION (child, parallel): child run {obs['n']} {obs.get('label')!r} "
            f"started (workflow {obs.get('workflow')}, now {obs.get('running')} "
            f"running).{note} It works in parallel — you will be notified when it "
            "finishes; keep going.")


def detach(obs: dict) -> str:
    """A background task started as its own process, or the reason it was refused."""
    if obs.get("rejected"):
        return f"OBSERVATION (detach REJECTED): {obs['reason']}"
    return (f"OBSERVATION (detach): background task {obs.get('label')!r} started "
            f"(id {obs.get('taskid')}, workflow {obs.get('workflow')}). It runs as its OWN "
            "process, independent of this reply — you will be notified HERE when it finishes "
            "and can then relay its result. Do NOT wait: finish this reply now (tell the user "
            "you started it and will report back).")


def children(obs: dict) -> str:
    """The child runs this leg knows, plus the background calls in flight."""
    bg_rows = background_status.lines(obs.get("background") or [])
    if not obs.get("rows"):
        # Never "none spawned": the registry is in-memory, so a RESUMED leg knows only this
        # leg's children; and background work in flight is named, not denied.
        if not bg_rows:
            return ("OBSERVATION (children): no record of a child in THIS leg — and none on "
                    "disk either, so none was started.")
        return ("OBSERVATION (children): no child run in THIS leg, and background work is "
                "in flight:\n" + "\n".join(bg_rows))
    lines = [f"- #{r['n']} {r['label']!r} [{r['workflow']}] {r['state']} · "
             f"{r['turns']} turns · {r['elapsed_s']}s"
             + (f" · {r['summary_head']}" if r["summary_head"] else "")
             + _salvaged(r)
             for r in obs["rows"]]
    return "OBSERVATION (children):\n" + "\n".join(lines + bg_rows)


def _salvaged(row: dict) -> str:
    """What an ORPHANED row adds: where the work is, and that nothing will be handed back.

    Only the orphan carries it (a live child's hand-back is copied into the parent's own
    artifacts/ on exit), so a reader meeting this suffix knows the engine is out of the loop
    and the directory is the deliverable.
    """
    if row.get("state") != ORPHANED:
        return ""
    landed = ", ".join(row.get("artifacts") or []) or "nothing in artifacts/"
    return (f"\n    started by an EARLIER LEG — not waitable, not killable. On disk: "
            f"{row.get('dir')} (hand-back: {landed})")


def kill(obs: dict) -> str:
    """What a kill reached: a background call, a finished child, or one stopping or stopped."""
    if obs.get("error"):
        return f"OBSERVATION (kill FAILED): {obs['error']}"
    if obs.get("handle"):
        # a background call is named by its handle and carries no `n`
        return (f"OBSERVATION (kill): background call `{obs['handle']}` cancelled. "
                + str(obs.get("note") or ""))
    if obs.get("already_finished"):
        return (f"OBSERVATION (kill): sub-workflow {obs['n']} had already finished "
                f"({obs['status']}).")
    if obs.get("status") == "stopping":
        # Told to stop and not yet exited (a model call no abort interrupts).
        return (f"OBSERVATION (kill): sub-workflow {obs['n']} was told to stop and is "
                "still winding down — its exit is announced like any other when it lands.")
    return f"OBSERVATION (kill): sub-workflow {obs['n']} terminated ({obs.get('status')})."


def wait(obs: dict) -> str:
    """Everything that finished while the run waited, and what is still running."""
    if obs.get("error"):
        return f"OBSERVATION (wait FAILED): {obs['error']}"
    parts = []
    for f in obs.get("finished", []):
        # the turn boundary announces an exit too, and which reporter wins is a race, so both
        # use `child`'s headline and `handback`'s wording
        got = handback.paths_line(tuple(f.get("collected") or ()))
        parts.append(child.finished_headline(
            mode=str(f.get("mode") or ""), n=f["n"], label=f["label"],
            status=f["status"], turns=f["turns"])
            + f":\n{f['summary']}" + (f"\n{got}" if got else ""))
    # only named here: the turn boundary right after this delivers it (`background.collect`)
    if landed := obs.get("background_landed"):
        parts.append(f"background call(s) {', '.join(landed)} LANDED — the real "
                     "observation follows below, tagged with its handle.")
    bg = (f"; background still running: {', '.join(obs['background_running'])}"
          if obs.get("background_running") else "")
    if obs.get("interrupted_by_user"):
        parts.append("Wait PAUSED — a user message just arrived (delivered next). Handle "
                     "it, then `wait` again for the still-running child(ren) "
                     f"{obs.get('still_running')}{bg} when you are ready to continue the "
                     "sequence.")
    elif obs.get("timed_out"):
        parts.append(f"wait timed out; still running: {obs.get('still_running')}{bg}")
    elif not parts:
        parts.append("nothing new finished")
    return "OBSERVATION (wait):\n" + "\n\n".join(parts)


#: Action kind -> its renderer.
RENDERERS = {"child": child_started, "detach": detach, "children": children, "kill": kill,
             "wait": wait}
