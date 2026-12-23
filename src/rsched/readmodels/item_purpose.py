"""What a maintenance row IS FOR: an internal ISSUE about the system, or a move in an EXCHANGE
between routines. The operator's words, 2026-12-23: *"we need to separate internal issues from
intra routine communication"*.

Both live in one ledger and the Messages page listed them under one `reports` chip. Measured on
the live stream the day this module was written: of 3,837 `R` rows the page serves, **1,716 are
replies** — a routine telling another that it shipped the thing, or closing the thread — and
2,121 raise something. Browsing "reports" therefore meant browsing two populations at once, and
the larger half of any recent window is traffic between machines that is already finished.

The rule is read from fields the ledger ALREADY carries, which is the whole reason it can be
trusted: nothing here reads prose, and no writer had to learn a new field.

* **`exchange`** — the row is a move in a thread: it carries `answers` (the one exchange a reply
  belongs to), `settles` (the many-rows terminal claim) or `closes` (the terminal
  acknowledgment, born settled). All three mean the row exists because another row did.
* **`issue`** — everything else a routine raised, plus every finding and decision. A row that
  OPENS a thread is an issue even when it hands work over: `supersedes` is deliberately not an
  exchange face, because folding rows makes this report their thread rather than ending it
  (docs/items.md § Reports), and a correction that takes over an earlier report is still
  somebody's problem to solve.
* **`""`** — a run's finish SUMMARY. It is not a maintenance item at all: it is a routine's own
  account of a run, and calling it either name would put a number on this page that answers no
  question. An absent purpose is rendered as no chip, never as a third group.

The asymmetry with `status` is deliberate. A status says how far a row has GOT and changes over
its life; a purpose says what the row was FOR and never changes once filed — which is why it is
derived here from the filing's own fields rather than stored, and why a settled issue stays an
issue rather than becoming an exchange when its reply lands.
"""

from __future__ import annotations

#: A row that raises something about the system: every finding, every decision, and a report
#: filing that opens a thread (including one that takes earlier rows over).
ISSUE = "issue"

#: A move in a thread between routines: a reply, a many-rows settlement, a closure.
EXCHANGE = "exchange"

#: A run's finish summary — neither, and shown as neither.
NONE = ""

#: The two purposes a maintenance item can have, in the order a reader meets them: what was
#: raised first, then the talk about it. The page's chips read this tuple, so a third purpose
#: would appear there by adding it here and nowhere else.
PURPOSES = (ISSUE, EXCHANGE)

#: The filing fields that make a report a move in an exchange. `answers` and `settles` name
#: what the reply disposes of; `closes` is the terminal acknowledgment that asks nothing back.
#: `supersedes` is NOT here — see the module docstring.
EXCHANGE_FIELDS = ("answers", "settles", "closes")


def of_report(row: dict) -> str:
    """One report filing's purpose, from the ledger row (or the served item — both carry the
    three fields under the same names, so one predicate answers for the writer and the reader).
    """
    return EXCHANGE if any(row.get(field) for field in EXCHANGE_FIELDS) else ISSUE


def of_item(item: dict) -> str:
    """A served item's purpose: a summary has none, a report is asked of `of_report`, and a
    finding or a decision is an issue by construction — self-audit raises them about this
    instance, and neither can be a reply to anything.
    """
    kind = str(item.get("type") or "")
    if kind == "summary":
        return NONE
    if kind == "report":
        return of_report(item)
    return ISSUE


def annotate(items: list[dict]) -> None:
    """Stamp `purpose` onto rows that are ABOUT TO BE SERVED, in place.

    The same seam `firstseen.annotate` uses, and for the same reason: the merge is memoized
    behind the stores' fingerprints and the summaries are merged in by the handler, so the one
    place that holds the whole set is the request. Annotating there keeps the purpose out of
    every cached row shape — it is derived, and a derived value in a shared memo is a second
    source of truth waiting to disagree.

    It must run BEFORE the filter and before the counts, or a purpose filter would read an
    absent key and a purpose count would be zero on a page that shows the rows.
    """
    for item in items:
        item["purpose"] = of_item(item)
