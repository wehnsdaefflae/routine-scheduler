"""Action claims a finish summary makes that the run's record does not back.

A summary stating a high-signal action the run never took is narrated unperformed work: the run
must take the action or drop the claim before it may finish. The check is deliberately NARROW —
a false reject blocks a legitimate finish, so precision beats recall:

- Only side-effecting kinds whose ENGINE TOKEN essentially never appears in prose except as a
  deliberate claim (`report`, `ask_user`, `schedule_run`, `create_routine`), matched as the
  literal token, never as a paraphrase ("asked the user").
- The token must sit within a short window of an affirmative completion verb, with no negation
  just before it ("did not file a report" is fine).
"""
from __future__ import annotations

import re
from collections.abc import Iterable

# action kind -> regex of affirmative completion verb stems that assert it was performed
_CLAIM_ACTIONS: dict[str, str] = {
    # "sent/send/open" deliberately absent for report: document-shipping verbs that a routine
    # whose deliverable is a PDF "report" writes in every honest summary
    "report": r"fil|submit|post|logg|escalat|rais",
    "ask_user": r"ask|question|escalat|surfac|prompt",
    "schedule_run": r"schedul|arm|queu",
    "create_routine": r"creat|materializ|scaffold|set up|built|generat",
}
_NEGATION = r"\b(?:not|no|never|without|didn'?t|couldn'?t|cannot|can'?t|skip)\b"
_WINDOW = 24  # max chars between the verb and the literal token, and the negation look-back
# A "report" beside document vocabulary is a DELIVERABLE, not the action: "compiled the LaTeX
# report", "the report PDF", "reports/analysis.pdf" claim no engine action.
_DOC_CONTEXT = re.compile(r"(?i)pdf|latex|\breports?/|\.(?:md|tex|html?)\b")


def unbacked_action_claims(summary: str, taken_kinds: Iterable[str], is_meta: bool) -> list[str]:
    """The sorted action kinds `summary` claims were performed that are NOT in `taken_kinds`.
    Empty for a meta routine (tag `meta`: it analyses and quotes OTHER runs' actions).

    `taken_kinds` is `loop.executed_kinds` — kinds that EXECUTED, per the one predicate
    `donothing.grounds_a_finish` — never the kinds the model merely emitted, which include held
    and refused actions. A kind that cannot ground a finish cannot back a claim either.
    """
    if is_meta or not summary:
        return []
    taken = set(taken_kinds)
    flagged: set[str] = set()
    for kind, verbs in _CLAIM_ACTIONS.items():
        if kind in taken or kind not in summary:
            continue
        # \b-bounded, so document paths and derived nouns ("reports/", "reporting") never trip
        token = rf"\b{re.escape(kind)}\b"
        pat = re.compile(
            rf"(?:{verbs})\w*.{{0,{_WINDOW}}}?{token}|{token}.{{0,{_WINDOW}}}?(?:{verbs})\w*",
            re.IGNORECASE,
        )
        for m in pat.finditer(summary):
            pre = summary[max(0, m.start() - _WINDOW):m.start()]
            if re.search(_NEGATION, pre, re.IGNORECASE):
                continue
            if kind == "report":
                seg = summary[max(0, m.start() - _WINDOW):m.end() + _WINDOW]
                if _DOC_CONTEXT.search(seg):
                    continue
            flagged.add(kind)
            break
    return sorted(flagged)
