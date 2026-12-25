"""The action kinds that RETIRED into a util capability, and the correction a run naming one is
given instead of a blank refusal.

The schema's refusal lists every kind without pointing at the replacement, so a run whose recipe
spells a retired kind would repeat the action until it dies. The correction is a diagnosis, never
an alias: an accepted alias keeps the dead word alive, which is also why an entry is dropped once
nothing on disk spells it. The replacement is a CAPABILITY, not a kind, so the correction names
that — never a util or its flags, and never "the same action under a new name".
"""

from __future__ import annotations

#: Why the two model-call kinds retired — one sentence both entries share.
_ONE_WAY_TO_BUY_INFERENCE = (
    "the operator's resolution of 2026-11-14 was to CONVERT FULLY: reaching a model is a "
    "capability a util carries, like every other thing a run reaches outside itself, so "
    "the engine keeps one way of buying inference instead of two")

#: What each retired kind DID, named as the capability a util carries now.
_COMPLETION = ("a scoped, stateless model completion — one prompt, one reply, no tools and"
               " no turns")
_TYPED = "a typed question put to a DECISION model, probabilities back rather than prose"

#: retired kind → (the capability that carries it now, why it retired).
RETIRED: dict[str, tuple[str, str]] = {
    "llm": (_COMPLETION, _ONE_WAY_TO_BUY_INFERENCE),
    "decide": (_TYPED, _ONE_WAY_TO_BUY_INFERENCE),
}


def hint(obj: dict) -> str:
    """The correction for an action naming a retired kind — "" when the kind is not one, since a
    diagnosis that fires on ordinary mistakes teaches the model to ignore it.
    """
    kind = str(obj.get("kind") or "")
    if kind not in RETIRED:
        return ""
    capability, why = RETIRED[kind]
    return (f"THE KIND IS RETIRED: `{kind}` is no longer an action — {capability} is a UTIL "
            f"CAPABILITY now, and {why}. Your CAPABILITIES section names the util that carries "
            f'it and `util name=list args=["<name>"]` prints its exact call form; what it '
            f"spends still books against this run's own meter, as the action's did. There is no "
            f"action to resend: make a `util` call instead. If your recipe still says "
            f"{kind!r}, it is out of date: say so in your finish summary so it gets corrected.")
