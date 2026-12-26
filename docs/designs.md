# Designs not yet built

Specs for work that is **decided but unbuilt**. Each `## ` entry states the problem from evidence,
the shape of the solution and the first increment, so whoever builds it does not have to re-derive
it. Nothing here describes current behaviour.

**An entry is an order, not a note.** Write one only for work that is decided. Delete it in the commit
that ships it, when its description moves to the document of the subsystem it belongs to. Delete it too
when the work stops being wanted.

**Who reads it.** The `scheduler-builder` routine reads every `## ` heading at the start of a run as
one of the sources of its queue. `self-audit`, which keeps the item ledger, gives each entry an
`in_progress` decision row whose detail names this file as where it was decided, so the Messages page
shows it ([items](items.md)). An entry no row quotes is listed there as an unrecorded order.

**An open question never goes here.** Only the builder reads this file, so a question would reach
nobody who can answer it. Ask it as a self-audit `D` row, which reaches the Decisions page, and write
the entry once it is answered. `tests/policy/test_working_docs.py` refuses a question heading.

An entry headed by an item id answers that finding. An entry decided in conversation, before any
finding exists, says so and carries none. Work that is known but undecided belongs in
[limits](limits.md).

---
