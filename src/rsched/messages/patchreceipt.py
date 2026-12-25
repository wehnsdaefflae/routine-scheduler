"""What became of the `config_patch` a question carried: the fields an answer records about it,
and what the asking run is told.

Answering never applies a patch — only the card's `approve & apply` control does, and it says so
with an explicit signal on the answer it then posts. So a patch has THREE dispositions: applied,
dismissed (the operator's own recorded act, never read out of answer prose), and nothing yet.
`APPLIED` is false for the last two; `DISMISSED` tells a verdict from an oversight. The record
states what the applying control reported; the target's config is not re-read here.
"""

from __future__ import annotations

from .withdraw import WITHDRAWN

#: The answer-record / API-row fields.
APPLIED = "config_patch_applied"
TARGET = "config_patch_target"
NOTE = "config_patch_note"
#: Whether anybody has RULED against the patch. `APPLIED` stays False beside it, so a reader
#: asking "is the live value the patched one?" still reads no.
DISMISSED = "config_patch_dismissed"

#: What the person who just answered reads (the HTTP response renders it on the card).
NOT_APPLIED_NOTE = ("the answer was recorded; the proposed config change was NOT applied. "
                    "Answering never applies a patch — use the card's `approve & apply` "
                    "button, which is still available.")
APPLIED_NOTE = ("the proposed config change was applied before this answer was filed — the "
                "live value is the patched one.")
DISMISSED_NOTE = ("the proposed config change was DISMISSED: it was decided against, so it is "
                  "not going to be applied. The live value is the old one — plan on that, and "
                  'do not wait for the "approve & apply" button to be pressed.')


def _carries_patch(record: dict) -> bool:
    patch = record.get("config_patch")
    return isinstance(patch, dict) and bool(patch)


def _target(record: dict) -> str:
    """The routine whose config the record's patch is for. The patch body's own `routine` is
    popped out at ask time, so `config_target` is what names another routine; with neither, the
    asker's own.
    """
    return str(record["config_patch"].get("routine") or record.get("config_target")
               or record.get("routine") or "")


def unruled(row: dict) -> bool:
    """Whether `row` is an answered patch nobody has ruled on — the Decisions page's UNAPPLIED
    band, the same test as `unapplied` in `static/components/decisions/taxonomy.js`.

    `APPLIED` is compared STRICTLY to False: an absent field means no verdict was recorded,
    which is not one that says "not applied".
    """
    return (bool(row.get("answered")) and not row.get(WITHDRAWN) and not row.get("meta")
            and bool(row.get("config_patch")) and row.get(APPLIED) is False
            and not row.get(DISMISSED))


def receipt(match: dict, *, applied: bool = False) -> dict:
    """The patch fields an answer to `match` must carry, or `{}` when it carries no patch.

    `applied` is the answer's explicit signal, set by the apply control after its change was
    verified. Said on the record AND in the note, because a silent non-application is
    indistinguishable from an applied one.
    """
    if not _carries_patch(match):
        return {}
    return {APPLIED: bool(applied), TARGET: _target(match),
            NOTE: APPLIED_NOTE if applied else NOT_APPLIED_NOTE}


def dismissal(match: dict) -> dict:
    """The patch fields a DISMISSAL writes onto an answer already filed, or `{}` with no patch.

    `APPLIED` is restated as False, so no reader has to combine two fields to learn that the
    live value is the old one.
    """
    if not _carries_patch(match):
        return {}
    return {APPLIED: False, DISMISSED: True, TARGET: _target(match), NOTE: DISMISSED_NOTE}


def carry(pair: dict, answer: dict) -> dict:
    """Copy the patch verdict from an answer FILE onto the answer pair a run consumes. Absent
    when the answer carried none; a dismissal rides along only when it was recorded.
    """
    if APPLIED in answer:
        pair[APPLIED] = bool(answer[APPLIED])
        if answer.get(TARGET):
            pair[TARGET] = str(answer[TARGET])
    if answer.get(DISMISSED):
        pair[DISMISSED] = True
    return pair


def digest_line(pair: dict) -> str:
    """The line the asking RUN reads under its answer, or "".

    Worded so it cannot be mistaken for its opposite: a model decides from it whether it may
    plan on the new value.
    """
    if APPLIED not in pair:
        return ""
    where = str(pair.get(TARGET) or "").strip()
    if pair[APPLIED]:
        return ("config_patch APPLIED — the proposed change is live"
                + (f" on {where}" if where else "") + "; plan on the new value.")
    # DISMISSED must not borrow a word of the unapplied line, which ends by naming the button
    # as still available: a run told to wait for a click that will not come re-proposes the
    # same change for ever.
    if pair.get(DISMISSED):
        return ("config_patch DISMISSED — the operator decided against the proposed change; it "
                "will not be applied" + (f" ({where} keeps its old value)" if where else "")
                + ". Plan on the live value and do not re-propose it unchanged.")
    return ("config_patch NOT APPLIED — read the live value before planning on it"
            + (f" ({where} is unchanged)" if where else "")
            + "; the operator's \"approve & apply\" button is still available.")


def pending_suffix(question: dict) -> str:
    """What a run reads under its own question that is STILL OPEN and carries a patch, or "".

    Not a verdict — there is no answer to judge. It says what is still true (the live value is
    the old one) and names the one control that applies the patch, by the label the operator
    sees on it.
    """
    if not _carries_patch(question):
        return ""
    where = _target(question).strip()
    return ("\n  carries a config_patch, NOT yet applied"
            + (f" ({where} still holds the old value)" if where else "")
            + ' — answering never applies it; only the "approve & apply" button does, on the '
              "Decisions page or on the question card itself (F807).")
