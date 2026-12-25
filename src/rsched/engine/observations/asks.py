"""Observations of `ask_user`, and the one wording of an ask-back on any blocking decision
(`dialog_reply`), which the library, secret-gate and reminder approvals share.

A question may never be answered, so every outcome says what is still open and what the run does
meanwhile.
"""

from __future__ import annotations


def dialog_reply(obs: dict, what: str, resubmit: str, until: str = "") -> str:
    """The ONE wording for the console's "ask back" on a blocking decision — the body every
    kind's observation (and the curated-reminder note) carries after its own head.

    The operator replied WITHOUT deciding. Their words come verbatim, then the move: address
    them and re-submit the action, which replaces the open record (`interact.handle_ask`
    supersedes by subject). One pattern for every kind; a kind supplies only its noun (`what`),
    how it is re-submitted, and what stays untouched until the operator decides (`until`).
    `obs` carries `qid` and `user_message` (`askback.still_pending`).
    """
    tail = f" {until}" if until else ""
    return (f"the user replied WITHOUT deciding — a dialog reply, NOT the answer; the {what} "
            f"stays open ({obs.get('qid')}):\n{obs.get('user_message', '')}\nAddress their "
            f"message, then {resubmit} — the re-submission replaces the open record.{tail}")


def ask_user(obs: dict) -> str:
    """How the ask ended, plus what the handler noted about its proof and superseded cards."""
    if err := obs.get("error"):
        # REFUSED before any record was filed: nothing is pending, nobody was asked.
        return f"OBSERVATION (ask_user REFUSED — no question was filed): {err}"
    return _outcome(obs) + (obs.get("proof_note") or "") + (obs.get("supersede_note") or "")


def _outcome(obs: dict) -> str:
    """One distinct sentence per way an ask can end."""
    if obs.get("batch"):
        # ONE action, N decision records; "blocking" is a recorded class, not a wait.
        return (f"OBSERVATION (ask_user): {obs['count']} questions filed as one batch "
                f"({obs['batch']}), {obs.get('blocking') or 0} marked blocking. They are "
                "on the user's Decisions page together; answers reach a future run. "
                f"Continue.{obs.get('refused_note') or ''}")
    if obs.get("decision"):
        # an access request settled by one of the typed decisions — the result
        # line already teaches scope (this run vs forever) and the way forward
        return f"OBSERVATION (ask_user — access request decided): {obs['result']}"
    if obs.get("answered"):
        via = f" (via {obs['source']})" if obs.get("source", "web") != "web" else ""
        return f"OBSERVATION (ask_user): the user answered{via}:\n{obs['answer']}"
    if obs.get("deferred_by_user"):
        return (f"OBSERVATION (ask_user): the user DEFERRED this question to a future run — "
                f"it stays open as deferred ({obs['qid']}). {_meanwhile(obs)}; their answer, if "
                "any, reaches a future run.")
    if obs.get("timed_out"):
        return (f"OBSERVATION (ask_user): no answer within {obs.get('timeout_min')}m — "
                f"question stays open as deferred ({obs['qid']}). {_meanwhile(obs)}; a late "
                "answer reaches a future run.")
    if obs.get("dialog"):
        return _asked_back(obs)
    return (f"OBSERVATION (ask_user): question filed as deferred ({obs['qid']}). The user will "
            "see it in the UI; the answer, if any, reaches a future run. Continue.")


def _meanwhile(obs: dict) -> str:
    """What the run does while its question stays open."""
    return (f"Proceed on your stated default: {obs['default']}"
            if obs.get("default") else "Continue and plan around it")


def _asked_back(obs: dict) -> str:
    """The user replied to a blocking ask without deciding it."""
    if obs.get("request"):
        # An access request is re-submitted by asking for the same ids again; its question
        # prose is where the answer goes.
        ids = ", ".join(obs["request"])
        return ("OBSERVATION (ask_user — access request): " + dialog_reply(
            obs, "request", f"ask again with ask_user and the same request ({ids}), its "
            "question answering them", "Nothing is granted until they decide."))
    return "OBSERVATION (ask_user): " + dialog_reply(
        obs, "question", "ask again with ask_user (the original question, or a sharper "
        "version)")


#: Action kind -> its renderer.
RENDERERS = {"ask_user": ask_user}
