"""A decision's PROOF — per option, what would have to be true for its answer to have been
carried out — and the states it moves through.

A record stores the AUTHORED proof per option plus the state that option has reached; whatever
a surface asks (`state_of`, `unproven`) is derived from that one map. Recording an answer does
not settle a decision that carries a proof: it stays open until an option's proof is positive.
A record with NO proof behaves as if this module did not exist. Pure — `proofcheck` runs the
predicates and writes the result.
"""

from __future__ import annotations

from rsched.core.ids import now_iso

#: An option offered and not selected.
OPEN = "open"
#: Selected — the actions it names have not been performed yet.
IN_PROGRESS = "in_progress"
#: An option that was not selected.
DECLINED = "declined"
#: The proof exists: the actions can be assumed performed.
POSITIVE = "positive"
#: The actions were performed and the proof is still absent — an unexpected event.
NEGATIVE = "negative"
#: Nobody here can check this option's predicate, so the routine vouches for its own work
#: (D357, the operator: "Record an unknown predicate as self-attested, so it leaves the
#: Unproven band"). It is not proof — nothing read the world — but it is not a promise still
#: owed either, so the row stops waiting beside the ones whose work really is outstanding.
SELF_ATTESTED = "self_attested"

#: Whose act is being proven: one only the operator can perform, or one of the routine's own.
#: Closed, so a routine always has to say who must act.
CATEGORIES = frozenset({"operator_act", "routine_act"})

#: The fields an option's proof must carry AT FILING: the computable check by id, what it reads
#: (so a reader can tell whether the check is even possible), and whose act is being proven.
REQUIRED = ("predicate", "reads", "category")

#: Which state a surface shows when the options disagree, lowest first. A positive proof clears
#: the row; a negative one is the loud case; an option nobody chose says nothing. A
#: self-attested option ranks UNDER negative: it clears the row on its own, but it must never
#: quiet a sibling whose check came back absent.
_RANK = (DECLINED, OPEN, IN_PROGRESS, SELF_ATTESTED, NEGATIVE, POSITIVE)
#: The states that leave a decision waiting: answered, and nothing yet says the work landed.
#: `self_attested` and `positive` are absent, which is what takes a row out of the Unproven
#: band; the console's `taxonomy.js` carries the same list.
UNPROVEN_STATES = (OPEN, IN_PROGRESS, NEGATIVE)


def problems(spec: object, options: list[str]) -> list[str]:
    """Why this per-option proof map may not be filed — empty when it may.

    Checked at FILING, because a proof invented after the answer proves whatever its author now
    wishes had been promised. One complaint per option, naming every field it is missing.
    """
    if not isinstance(spec, dict):
        return ["`proof` must be an object keyed by the option it proves"]
    out: list[str] = []
    for option in options:
        entry = spec.get(option)
        if not isinstance(entry, dict):
            out.append(f"option {option!r} has no proof — every option needs one at filing, "
                       f"so the answer can be checked rather than assumed")
            continue
        if missing := [f for f in REQUIRED if not str(entry.get(f) or "").strip()]:
            out.append(f"option {option!r}: its proof needs {', '.join(missing)} — a "
                       f"predicate id, what it reads, and whose act it proves")
        category = str(entry.get("category") or "").strip()
        if category and category not in CATEGORIES:
            out.append(f"option {option!r}: category {category!r} is not one of "
                       f"{sorted(CATEGORIES)} — an act only the operator can perform, or "
                       f"one of this routine's own")
    if stray := sorted(set(spec) - set(options)):
        out.append(f"proof names option(s) the decision does not offer: {stray}")
    return out


def filed(spec: dict) -> dict:
    """The proof map as it is STORED on a fresh decision record: the authored spec kept whole,
    every option `open`.
    """
    return {option: {**entry, "state": OPEN} for option, entry in spec.items()}


def answered(proof: dict, choice: str) -> dict:
    """That map after the operator answered: the chosen option `in_progress`, the rest
    `declined`.

    A choice matching no option leaves every state untouched: prose selects nothing, and must
    never read as a selection.
    """
    if choice not in proof:
        return {option: dict(entry) for option, entry in proof.items()}
    return {option: {**entry, "state": IN_PROGRESS if option == choice else DECLINED}
            for option, entry in proof.items()}


def checked(proof: dict, option: str, *, found: bool) -> dict:
    """That map after the check ran for `option`: `positive` or `negative`.

    The check reads the world, not the record, so it is not gated on the option's prior state.
    KeyError for an option the decision never offered: a typo must not write a state nobody
    asked for.
    """
    if option not in proof:
        raise KeyError(f"this decision offers no option {option!r} — its options are "
                       f"{sorted(proof)}")
    entry = {**proof[option], "state": POSITIVE if found else NEGATIVE, "checked_ts": now_iso()}
    return {**proof, option: entry}


def attested(proof: dict, option: str) -> dict:
    """That map once the instance has admitted it cannot check `option`'s predicate: the chosen
    option is `self_attested`, the routine's own word that the work landed.

    Recorded on the same terms as a check — stamped, and never for an option the decision did
    not offer — because it is read in the same place as one. It is not a verdict about the
    world: nothing was read. It says nobody here will ever read anything, which is the fact a
    row waiting in the Unproven band is otherwise hiding.
    """
    if option not in proof:
        raise KeyError(f"this decision offers no option {option!r} — its options are "
                       f"{sorted(proof)}")
    entry = {**proof[option], "state": SELF_ATTESTED, "checked_ts": now_iso()}
    return {**proof, option: entry}


def state_of(record: dict) -> str:
    """The decision's proof state — the highest-ranked state its options have reached, or ""
    when the record carries no proof at all.
    """
    states = [str(entry.get("state") or "")
              for entry in (record.get("proof") or {}).values()
              if isinstance(entry, dict)]
    known = [s for s in states if s in _RANK]
    return max(known, key=_RANK.index) if known else ""


def unproven(record: dict) -> bool:
    """Was this decision ANSWERED while nothing has yet shown the work landed?

    True while the chosen option is `in_progress` or came back `negative`, or the answer
    selected no option; False once any option is `positive` or `self_attested`, and for a
    record with no proof.
    """
    return bool(record.get("answered")) and state_of(record) in UNPROVEN_STATES


def carry(pair: dict, record: dict) -> dict:
    """Copy the proof map from a decision RECORD onto the answer pair a run consumes. Absent
    when the decision carried no proof, so no reader learns to expect it.
    """
    if isinstance(record.get("proof"), dict) and record["proof"]:
        pair["proof"] = record["proof"]
    return pair


def digest_line(pair: dict) -> str:
    """The line the asking RUN reads under its answer, or "": that the answer is conditional,
    naming the predicate and what it reads — so a run does not record the item as closed and
    plan on it before the proof turns up.
    """
    entry = next((e for e in (pair.get("proof") or {}).values()
                  if isinstance(e, dict) and e.get("state") in (IN_PROGRESS, NEGATIVE)), None)
    if not entry:
        return ""
    return (f"proof: this answer is CONDITIONAL — `{entry.get('predicate')}` over "
            f"{entry.get('reads')} is what shows the work landed, and the decision stays "
            f"open until it does"
            + (". It was checked and came back ABSENT: say what happened before building on "
               "the answer" if entry.get("state") == NEGATIVE else ""))
