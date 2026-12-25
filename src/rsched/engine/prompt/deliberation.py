"""Deliberation levels — how much of the model's thinking lands ON PAPER.

The `say` field (plus a notes discipline at the top stop) is the only reasoning that survives
between turns: thinking tokens are ephemeral, so context the model does not write down does not
exist for any later turn. The user picks a stop per routine or conversation
(`config.DELIBERATION_LEVELS`). This module is the ONE owner of the per-level wording: the
harness contract words the say contract from it at boot, and a mid-run switch re-words it with
an engine note at the turn boundary (`engine/loop/switches.py`).
"""

from __future__ import annotations

from rsched.config import DEFAULT_DELIBERATION, DELIBERATION_LEVELS

# The two upper stops license knowledge BEYOND the run (subject conventions, base rates, prior
# art), which is what makes narration cognitive work rather than status reporting. "subject",
# not "field": "field" would collide with the JSON field the sentence is about.
_DELIBERATE = ('The "say" field is your narration: lead with what the last '
               "observation taught you, add the context that informs it — including "
               "what you know beyond this run (subject conventions, base rates, prior "
               "art) when it bears on the step — then why this action. 2-4 sentences; "
               "give a decision a short paragraph.")

#: The say-contract sentence per stop; `standard` is the finding-first baseline, and the top
#: stop differs from `deliberate` only by its standing note.
_SAY_CONTRACT = {
    "terse": ('The "say" field is ONE terse clause — why this action; spend a full '
              "sentence only on a decision or a surprise."),
    "standard": ('The "say" field is your narration: lead with what the last observation '
                 "taught you, then why this action — a few words for routine steps, 2-3 "
                 "sentences when you decide between options, change direction, or hit a "
                 "surprise."),
    "deliberate": _DELIBERATE,
    "think-on-paper": _DELIBERATE,
}

#: The paragraph only the top stop adds: written reasoning at every direction-shaping action,
#: through the turn-free `note` field, which survives compaction and reaches the next run.
_STANDING_NOTE = (
    "Deliberation is part of your work product: give every action that shapes the run's "
    "direction (finish, child, ask_user, entering a new stage) a `note` carrying "
    "your deliberation — the options you saw, the context and outside knowledge you "
    "brought, your judgment and why. It lands in state/notes.md; decide from what you "
    "wrote, not from memory."
)


def normalize(level: str) -> str:
    """`level`, or the default stop for a value that is not one."""
    return level if level in DELIBERATION_LEVELS else DEFAULT_DELIBERATION


def say_contract(level: str) -> str:
    """The sentence the harness contract carries for `level`."""
    return _SAY_CONTRACT[normalize(level)]


def standing_note(level: str) -> str:
    """The standing paragraph, "" below the top stop."""
    return _STANDING_NOTE if normalize(level) == "think-on-paper" else ""


def switch_note(old: str, new: str) -> str:
    """The engine note a mid-run switch appends so the model learns the new contract."""
    new = normalize(new)
    note = (f"deliberation level switched mid-run: {normalize(old)} → {new}. "
            f"From now on: {say_contract(new)}")
    extra = standing_note(new)
    return f"{note} {extra}" if extra else note
