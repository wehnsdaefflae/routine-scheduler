"""Observations of the shared-library kinds: `write_util`, `remove_util`, `read_rule`,
`write_rule`.

A write here reaches every other routine, so the wording says what landed, what it was checked
against, and — for a refusal — which check stopped it.
"""

from __future__ import annotations

from .asks import dialog_reply

#: An ask-back on a library write's approval, per kind: how the action is re-submitted and what
#: stays untouched until the operator decides — the two blanks of `dialog_reply`.
_ASKED_BACK = {
    "write_util": (("re-submit write_util {name!r} (as it was, or revised in light of their "
                    "message), your answer in its `say`"),
                   "Nothing reaches the library until they approve."),
    "remove_util": ("re-submit remove_util {name!r}, your answer in its `say`",
                    "The util stays in the library until they approve."),
    "write_rule": (("re-submit write_rule {name!r} (as it was, or revised in light of their "
                    "message), your answer in its `say`"),
                   "The rule is unchanged until they approve."),
}


def _asked_back(obs: dict, kind: str) -> str:
    """The approval this write is waiting on got an ask-back: the operator's words and the way
    to re-submit, in the one wording every blocking decision shares.
    """
    resubmit, until = _ASKED_BACK[kind]
    head = f"{obs['name']!r}" if kind != "write_rule" else obs["name"]
    return (f"OBSERVATION ({kind} {head}): "
            + dialog_reply(obs, "approval", resubmit.format(name=obs["name"]), until))


def write_util(obs: dict) -> str:  # noqa: PLR0911 — one distinct sentence per outcome of the gate
    """The util committed, or the check that stopped it."""
    if obs.get("dialog"):   # an ask-back also carries `pending_approval`
        return _asked_back(obs, "write_util")
    if obs.get("pending_approval"):
        return (f"OBSERVATION (write_util {obs['name']!r}): approval requested from the user "
                f"({obs['qid']}). It is NOT active yet; continue with other work or wait.")
    if obs.get("declined"):
        if obs.get("reason"):   # the engine refused it before any ask: say why, not "the user"
            return f"OBSERVATION (write_util {obs['name']!r} REFUSED: {obs['reason']})."
        return (f"OBSERVATION (write_util {obs['name']!r} DECLINED by the user). "
                "Do not retry it.")
    if obs.get("edit_failed"):
        return (f"OBSERVATION (write_util {obs['name']!r} edit mode: NOT applied — "
                f"{obs.get('reason', '')})")
    if obs.get("read_failed"):
        # not a selftest verdict: the source was never read
        return (f"OBSERVATION (write_util {obs['name']!r}: NOT applied — the `path` file could "
                f"not be read: {obs.get('reason', '')}. `path` is read under this run's "
                "readable roots only; copy the file into this routine's own directory or "
                "pass `content`. The selftest was not run.)")
    if obs.get("header_ok") is False:
        # not a selftest verdict: the selftest never ran
        probs = "\n".join(f"- {p}" for p in (obs.get("problems") or []))
        return (f"OBSERVATION (write_util {obs['name']!r}: docstring HEADER violations — "
                f"not saved, the selftest was not run):\n{probs}\n"
                "Fix the docstring header lines (not the test logic) and write_util again.")
    if not obs.get("selftest_ok"):
        return (f"OBSERVATION (write_util {obs['name']!r}: selftest FAILED — not committed):\n"
                f"{obs.get('output', '')}\n{_selftest_phase(obs.get('output') or '')}"
                "Fix the script and write_util again.")
    return (f"OBSERVATION (write_util {obs['name']!r}: selftest passed, "
            f"{'created' if obs.get('created') else 'revised'} and committed). "
            "You can now run it with the util action.")


def _selftest_phase(output: str) -> str:
    """Name WHICH PHASE a refused util write failed in, when the captured traceback says.

    Deepest frame `in <module>`: the script failed to import and no check ran. Inside a
    function: it loaded and a check failed. The repairs are opposite, so the reader is told
    which. An unrecognised shape adds nothing.
    """
    frames = [ln for ln in output.splitlines() if ln.lstrip().startswith('File "')]
    if not frames:
        return ""
    if frames[-1].rstrip().endswith("in <module>"):
        return ("It failed AT IMPORT — the last frame is module level, so no selftest check ran "
                "yet: the script does not load (a syntax error, a missing import, or a name the "
                "dispatch references but the file does not define). Fix the load, not the test "
                "logic.\n")
    return ("It failed INSIDE a check — the script loaded and ran, so the selftest itself is "
            "what objected. The last frame names where.\n")


def remove_util(obs: dict) -> str:
    """The util removed, or why it is still in the library."""
    if obs.get("dialog"):
        return _asked_back(obs, "remove_util")
    if obs.get("declined"):
        reason = obs.get("reason")
        return (f"OBSERVATION (remove_util {obs['name']!r} DECLINED"
                + (f": {reason}" if reason else " by the user") + "). Do not retry it.")
    if obs.get("pending_approval"):
        return (f"OBSERVATION (remove_util {obs['name']!r}): approval requested from the "
                f"user ({obs['qid']}). It is NOT removed yet; continue with other work.")
    if obs.get("missing"):
        return (f"OBSERVATION (remove_util {obs['name']!r}): no such util — nothing to "
                "remove (see `util name=list`).")
    if obs.get("callers"):
        return (f"OBSERVATION (remove_util {obs['name']!r} REFUSED): still called by "
                f"{', '.join(obs['callers'])}. Remove or update those callers first.")
    return (f"OBSERVATION (remove_util {obs['name']!r}: removed from the library and "
            "committed — recoverable from git history).")


def read_rule(obs: dict) -> str:
    """The rule's text, or the library's list — and whether each rule binds this run."""
    if obs["name"] == "list":
        rows = "\n".join(f"- {r['slug']}{' (binds you)' if r['held'] else ''}: "
                         f"{r['summary']}" for r in obs["rules"]) or "(library is empty)"
        return ("OBSERVATION (read_rule list) — general rules in the shared library. One you "
                "do not hold applies to THIS run only; which rules bind you is the user's "
                f"call:\n{rows}")
    if obs.get("missing"):
        avail = ", ".join(obs.get("available") or []) or "(none)"
        return (f"OBSERVATION (read_rule): no rule named {obs['name']!r}. "
                f"Available: {avail}.")
    binds = (" — this rule BINDS you" if obs.get("held")
             else " — you do not hold this rule; it applies for the rest of this run only")
    return (f"OBSERVATION (read_rule {obs['name']}, {obs['lines']} lines{binds}). "
            "It states a principle: apply it to the case in front of you.\n"
            f"{obs['content']}")


def write_rule(obs: dict) -> str:
    """The rule committed and whom it binds, or why it is unchanged."""
    if obs.get("dialog"):
        return _asked_back(obs, "write_rule")
    name = obs["name"]
    if obs.get("written"):
        who = ", ".join(obs.get("holders") or []) or "no routine yet"
        verb = "authored" if obs.get("created") else "revised"
        return (f"OBSERVATION (write_rule {name}): {verb} and committed to the shared "
                f"library. It binds: {who} — each picks the new text up at its next run.")
    if obs.get("lint_ok") is False:
        return (f"OBSERVATION (write_rule {name}) — REJECTED, the rule is unchanged:\n- "
                + "\n- ".join(obs.get("problems") or []))
    if obs.get("pending_approval"):
        return (f"OBSERVATION (write_rule {name}): waiting on the user's approval "
                f"({obs.get('qid')}). The rule is unchanged until they answer.")
    if obs.get("declined"):
        answer = obs.get("answer")
        return (f"OBSERVATION (write_rule {name}): NOT applied — "
                + (f"the user answered {answer!r}." if answer
                   else str(obs.get("reason") or "declined.")))
    return (f"OBSERVATION (write_rule {name}): not applied — "
            f"{obs.get('reason') or 'the edit could not be resolved'}")


#: Action kind -> its renderer.
RENDERERS = {"write_util": write_util, "remove_util": remove_util, "read_rule": read_rule,
             "write_rule": write_rule}
