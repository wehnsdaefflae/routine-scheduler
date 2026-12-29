"""Observations of `report` — a filing, each refusal, and a hook sent inside the run tree.

A filed report starts no run and closes no row its fields do not name, so the wording says what
became of every field the run set.
"""

from __future__ import annotations

from rsched.messages.reports.threads import TRIAGE_READER
from rsched.runs import recipients


def report(obs: dict) -> str:
    """The report's fate: sent up or down the run tree, refused, filed, or not written."""
    if obs.get("runtree"):
        # first: a hook has no ledger row, and the filing wording would call it a failed write
        return _runtree(obs)
    if (refused := _refusal(obs)) is not None:
        return refused
    if obs.get("filed"):
        return _filed(obs)
    return ("OBSERVATION (report: could NOT write the reports log (I/O error) — the "
            "report was not filed. Continue your own task; put it in your finish summary "
            "instead.)")


def _runtree(obs: dict) -> str:
    """A run-tree hook — `target: parent` / `child:<label>` (engine/children/runtree.py): it
    carries `delivered` and a `hook` id, never `filed` and an `R<n>`.
    """
    if not obs.get("delivered"):
        if refused := obs.get("refused"):
            return f"OBSERVATION (hook NOT sent — {refused})"
        return ("OBSERVATION (hook to "
                f"{obs.get('target')!r} FAILED to be written (I/O error) — it was not "
                "delivered and nothing is queued. Say it in your finish summary instead.)")
    return (f"OBSERVATION (hook {obs.get('hook')} sent to {obs.get('addressee')!r} — "
            f"{obs.get('note')}.)")


def _refusal(obs: dict) -> str | None:
    """Why nothing was filed, or None for a report that was not refused."""
    if obs.get("self_target"):
        return ("OBSERVATION (report: a routine cannot address a report to itself — drop "
                "`target` to send it to triage, or keep the thought in a `note`.)")
    if obs.get("unknown_target"):
        return (f"OBSERVATION (report: no routine {obs.get('target')!r}. Close matches: "
                f"{obs.get('suggestions') or 'none'}; all routines: "
                f"{obs.get('valid_targets')}. Retry with one of those, or drop `target` "
                "to send it to triage.)")
    if obs.get("target_unreachable"):
        # The STATE and LAST RUN DATE are the substance: `disabled` may be a pause,
        # `retired` (a finish line reached) is permanent.
        when = (f"it last ran {obs['last_run']} ({obs.get('last_run_state')})"
                if obs.get("last_run") else f"{obs.get('last_run_state')}")
        # Where the work went: a routine is usually off because its work MOVED.
        return (f"OBSERVATION (report REFUSED — {obs.get('target')!r} is "
                f"{obs.get('state')}: {obs.get('because')}, and {when}. "
                f"{obs.get('reason')} "
                f"{recipients.render(obs.get('suggestions') or [])})")
    if cap := obs.get("thread_cap"):
        return (f"OBSERVATION (report REFUSED — you already have {len(obs['open_to_target'])} "
                f"reports open to {obs.get('target')!r}, and {cap} parallel threads to one "
                f"owner is the limit): {', '.join(obs['open_to_target'])}, oldest first. A "
                f"fourth thread does not raise the priority of the first three — it makes "
                f"the owner re-triage the same ground. Re-emit this report with "
                f"`supersedes` naming the ones it takes over (start with "
                f"{obs.get('oldest')!r}), or with `answers` if it replies to one. Nothing "
                "was filed.)")
    if obs.get("unusable"):   # a clause PER ID, worded by `supersedable`
        # MIGRATION(expires=2027-02-01): a refusal recorded before the per-id reasons
        # carries bare ids; the archived runs holding one rotate out of `runs/` by then.
        pairs = [(u, "cannot be taken over") if isinstance(u, str) else u
                 for u in obs["unusable"]]
        return ("OBSERVATION (report REFUSED — `supersedes` names rows that cannot be "
                f"taken over: {'; '.join(f'{r} {c}' for r, c in pairs)}. "
                "Nothing was filed; re-emit without them.)")
    if obs.get("undeliverable_disposal"):
        return _undeliverable_disposal(obs)
    return None


def _undeliverable_disposal(obs: dict) -> str:
    """`answers`/`settles` on a row another reader owns. The two cases have different moves: a
    row delivered elsewhere is its owner's to answer, an unrouted one must reach an owner first.
    """
    parts = []
    if elsewhere := obs.get("elsewhere") or []:
        named = ", ".join(f"{rid} → {owner or 'unknown'}"
                          for rid, owner in elsewhere)
        parts.append("delivered to another routine, so only that routine disposes of "
                     f"it: {named}. Reply to its owner instead, or re-emit with "
                     "`supersedes` naming it to take the thread over")
    if unrouted := obs.get("unrouted") or []:
        parts.append("NOT ROUTED YET — unaddressed, so it sits in triage and only "
                     f"triage ({TRIAGE_READER}) disposes of it: {', '.join(unrouted)}. "
                     "Route it first (a report with `supersedes` naming it and a "
                     "`target`), then the owner settles it")
    return ("OBSERVATION (report REFUSED — `answers`/`settles` dispose of a row only "
            "for the routine the row was delivered TO. " + "; and ".join(parts)
            + ". Nothing was filed.)")


def _filed(obs: dict) -> str:
    """A filed report: its id, who reads it, and what became of each field the run set."""
    where = (f"delivered to {obs['target']!r} — it reads this on its next scheduled "
             "run (no run was started)" if obs.get("target")
             else "unaddressed, so it goes to triage")
    # The target reads its inbox, but nothing STARTS a run of it: "its next scheduled run"
    # names no time. Said in the turn that filed it, because only the sender can choose
    # triage instead — and the filing stands either way (F1082).
    if obs.get("starts_no_run"):
        ran = (f"it last ran {obs['last_run']} ({obs.get('last_run_state')})"
               if obs.get("last_run") else f"{obs.get('last_run_state')}")
        where = (f"delivered to {obs['target']!r} — but NOTHING STARTS A RUN of it: "
                 f"{obs.get('why')}, so it reads this only on a run the operator starts by "
                 f"hand, and {ran}. It was filed and nothing was lost. If it should be read "
                 "sooner, file it again without `target` — triage is read")
    took = (f" It TAKES OVER {', '.join(obs['supersedes'])}: they leave triage now and "
            f"settle when this one does, so do not route them again."
            if obs.get("supersedes") else "")
    # A cut detail is named with the size of the loss; only the DELIVERY lost it —
    # the ledger row keeps it whole — so nothing needs re-filing.
    cut = (f" Its detail was TRUNCATED IN DELIVERY: {obs['detail_truncated']} "
           "characters past the cap did not reach the reader's prompt. Nothing needs "
           "re-filing: the ledger row keeps it whole and the delivered copy points the "
           "reader at that row for the rest."
           if obs.get("detail_truncated") else "")
    # `options` also filed a decision for the operator: say the card exists and
    # that his answer comes back to this routine's inbox.
    decided = (" Its `options` also filed it as an OPEN DECISION for the user "
               f"({obs['decision_qid']}): it is on his Decisions page now, counted "
               "on your routine card, and his answer arrives in YOUR inbox for your "
               "next run — so do not also ask it as an ask_user."
               if obs.get("decision_qid") else "")
    # The `closes` was dropped because it completed nothing. Said HERE, in the turn
    # that filed it: the filing stands, so the only thing that makes this a correction
    # rather than a silent no-op is that the run reads what became of the field.
    dropped = (" Your `closes` was DROPPED — it completes a disposal, and this report "
               "names none: the notice is filed as owing NO reply back, and it settled "
               "no row. Name the row in `answers` or `settles` if you meant to dispose "
               "of one." if obs.get("closes_dropped") else "")
    # The prose claims a disposal no FIELD performs: the row stays open. Not a
    # refusal — the prose may be a citation this check read as a claim.
    said = (" Your text says it disposes of "
            f"{', '.join(obs['claimed_not_disposed'])}, but `answers`, `settles` and "
            "`supersedes` name none of them — so " +
            ("that row stays" if len(obs["claimed_not_disposed"]) == 1
             else "those rows stay") +
            " open, counted in every backlog, and its recipient cannot close it for "
            "you (a row is disposed of only for the routine it was delivered TO). "
            "Re-file with the id in the right field if you meant it."
            if obs.get("claimed_not_disposed") else "")
    return (f"OBSERVATION (report filed as {obs.get('id')}: {obs.get('title')!r} — "
            f"{where}.{took}{cut}{dropped}{decided}{said} Refer to it by that id if "
            "you mention it again. Continue your own task.)")


#: Action kind -> its renderer.
RENDERERS = {"report": report}
