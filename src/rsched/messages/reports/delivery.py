"""An addressed report AS ITS TARGET READS IT: the clipped detail, the message text and the marks
on the inbox record. Pure functions — nothing here touches the ledger.

The ledger row keeps a report's detail whole; only the delivered copy is cut, because that text
rides in another run's prompt. The marks are written at the filing and read back at the drain,
so both ends spell them here.
"""

from __future__ import annotations

from .disposal import Disposal

#: The cap on a DELIVERED detail — a prompt-budget decision; the stored row is never cut.
DETAIL_MAX = 4000

#: What a cut detail says where it lands. It names only routes that exist, the one any recipient
#: can take first: the API route a routine's own token may GET, then the ledger file for the
#: reader whose roots reach it.
TRUNCATION_NOTE = ("\n\n[TRUNCATED: {dropped} more characters were cut here at the "
                   "{cap}-character cap on a DELIVERED report. Row {item_id} holds this detail "
                   "WHOLE — read it from the API route /api/items, which any routine token may "
                   "GET (the Messages page shows the same row), or in .control/reports.jsonl "
                   "where your roots reach that file; the sender does not re-file it.]")

#: Stands in for the row id while a clip is MEASURED before the id is minted. The same width
#: class as a real id, so the reserved width cannot come out short.
_ID_PLACEHOLDER = "R000000"


def clip_detail(detail: str, item_id: str = "") -> tuple[str, int]:
    """The detail as it is DELIVERED, plus how many characters were dropped.

    `item_id` names the row holding the rest. The dropped count is the same with or without it,
    so the filer's observation (measured before an id exists) and the delivery agree.
    """
    text = str(detail or "")
    if len(text) <= DETAIL_MAX:
        return text, 0
    # Reserve the note's WORST-CASE width (the count never exceeds the input's own length) and
    # compute the dropped count once against it: re-measuring a note whose width changes with
    # the count's digits can state two different figures.
    reserve = len(TRUNCATION_NOTE.format(dropped=len(text), cap=DETAIL_MAX,
                                         item_id=_ID_PLACEHOLDER))
    kept = max(0, DETAIL_MAX - reserve)
    dropped = len(text) - kept
    return (text[:kept] + TRUNCATION_NOTE.format(dropped=dropped, cap=DETAIL_MAX,
                                                 item_id=item_id or _ID_PLACEHOLDER), dropped)


def message_text(item_id: str, sender: str, title: str, detail: str,
                 disposal: Disposal | None = None) -> str:
    """The prose a delivered report becomes in the target's prompt — one wording for the boot
    drain and the mid-run injection, so a resumed prompt reads like a live one.

    Settled rows are NAMED in the head: they are the recipient's own rows, and a reader who
    cannot see which ones were disposed of has to go and look them up.
    """
    disposal = disposal or Disposal()
    answers, closes = disposal.answers, disposal.closes
    head = f"REPORT {item_id} from routine `{sender}`"
    if disposal.closes_dropped:
        # It asks nothing back and says so, but it claims no closure either.
        head += " (no reply needed — settles no row)"
    if answers and closes:
        head += f" (answering {answers} — closes the exchange, no reply needed)"
    elif answers:
        head += f" (answering {answers})"
    if disposal.settles:
        rows = ", ".join(disposal.settles)
        head += (f" (settles {rows} — no reply needed)" if closes and not answers
                 else f" (settles {rows})")
    body = [head, "", title]
    if detail:
        body += ["", detail]
    return "\n".join(body)


def delivery_marks(report_id: str, sender: str, disposal: Disposal | None = None) -> dict:
    """The keys an addressed report's inbox record carries on top of the `msg-*` shape.

    `closes` marks a reply that ENDS a thread: it owes nothing back and is not freight, so the
    run gate does not fire a run for it. `no_reply` marks a notice whose `closes` was dropped:
    it owes nothing back either, but nobody has read it yet, so it IS freight.
    """
    disposal = disposal or Disposal()
    return {"report": str(report_id), "from": str(sender),
            **({"closes": True} if disposal.closes else {}),
            **({"no_reply": True} if disposal.closes_dropped else {})}


def owes_reply(msg: dict) -> bool:
    """Does this drained report message owe its reader an answer? Neither a closure nor a
    notice that asked for none does — asking a run to answer "thanks, done" never ends.
    """
    return not (msg.get("closes") or msg.get("no_reply"))
