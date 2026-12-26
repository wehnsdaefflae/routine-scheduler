---
slug: photo-inventory-to-deliverable
title: Build a complete inventory from photos and derive a usable plan from it
when: 'You have photos of a space — a pantry, a garage, a wardrobe, a shelf — and want everything in them catalogued, a concrete plan built from what is there, or both.'
tags:
- inventory
- photo-analysis
- artifacts
- decisions
axis: the SPACE and the thing built from it vary (a pantry becomes a meal or a shopping list, a garage a repair plan, a wardrobe a list of what to give away), while the identification loop, asking in the conversation and carrying a correction through every file stay fixed
updated: '2026-12-26'
setup:
  permissions:
  - shell
  rules:
  - web-research
  - evidence-discipline
  connections: {}
  fs_read_roots:
  - '{{photo_set}}'
  fs_write_roots: []
  note: >-
    Grant READ on the folder that holds `{{photo_set}}`; photos attached to the conversation need
    no grant. `shell` is there to cut full-resolution crops out of the photos: leave it off where
    your catalog already holds a capability that crops an image. The inventory, the crops and the
    plan are written to the conversation's own `artifacts/`.
---

## Parameters

- `{{photo_set}}` — the photos of the space, as paths or attachments.
- `{{domain}}` — what the space is (kitchen, fridge and pantry; a garage; a wardrobe).
- `{{inventory}}` — the file that lists every item. Default: `artifacts/inventory.md`.
- `{{deliverable}}` — what to build from the inventory (a meal to cook today, a repair plan).
- `{{deliverable_file}}` — where that lands. Default: a file in `artifacts/` named after it.
- `{{urgency_rule}}` — what makes an item time-critical (perishable, no use-by date on repacked
  food, a part that is wearing out).
- `{{brief_questions}}` — the two to four questions that shape `{{deliverable}}` (time and
  effort, who it is for, which direction).

## Instructions

1. **Enumerate exhaustively first.** Walk every photo, number every distinct item, and record it
   in `{{inventory}}` with a stable id, location, description, estimated amount and a status.
   The bar is complete, no exceptions: an item you cannot name still gets a row, marked
   unidentified.
2. **Crop to resolve, never squint.** For anything ambiguous, cut a tight full-resolution crop of
   that one item into `artifacts/crops/` and view it. Confirm that its subject is the item you
   mean before you use it: a wide crop that holds a neighbour's subject spoils the whole round
   trip. Read `crop-and-identify.md` when you start this loop.
3. **Ask in the conversation, in prose.** You may file a decision card, but always put the
   question, the options and your recommendation in the reply as well: that is the surface the
   user reads. Embed images inline (`![label](path)`) instead of listing filenames; never send
   the user to hunt for a path.
4. **Batch the questions tightly.** One message, numbered; each question with its crop, what you
   can already tell, two to four plausible answers and a marked default. State the open count in
   every reply ("40 of 42 identified, two open").
5. **Never fill silence with guesses.** While `{{brief_questions}}` are unanswered, say so, build
   `{{deliverable}}` on clearly labelled defaults and offer named variants. Retune to the real
   answers the moment they arrive. Never ask for a direction before the inventory that
   constrains it is in.
6. **Check the record, not your memory,** when the user asks whether an answer arrived or why
   something is open. Read the recorded questions and answers, cite exact ids, times and sources,
   and admit a timing mistake plainly.
7. **Build `{{deliverable}}` around `{{urgency_rule}}`.** Lead with what is racing the clock, say
   which urgent items the plan clears and which it leaves behind, and stay inside the effort the
   user gave you.
8. **A correction by the user is authoritative, also about items no photo shows.** Add what they
   report under a new id, flagged "not visible in any photo — on your word". Strike consumed
   items out instead of deleting them. Keep a list of every visual call they overturned.
9. **When the user asks you to compare two items,** cut both at full resolution, view them side by
   side, say what each shows, and name which of your earlier assignments was wrong. Two variants
   of the same thing is a valid outcome; do not force one of them to be an error.
10. **Carry every correction through all files, then verify.** A changed item invalidates its row
    and every derived file that referred to it. Search the files for the superseded term and fix
    what turns up until the search is clean. Read `correction-sweep.md` when you do this.
11. **Be honest about substitutions.** Where the plan needs something the user lacks, use a small
    table: the ideal, what they have, and a verdict that names the real compromise. Say what
    would remove the compromise, and adjust quantity and technique where the substitute behaves
    differently.
12. **Offer a late decision point** where two plans share an early path ("both start the same;
    decide after twenty minutes") instead of forcing a choice up front.
13. **Report a gap in a tool or a surface with evidence from this run:** exact ids, the quoted
    card, the damage it caused, never recollection. Group related gaps under one cause.
14. **Close out.** Mark the goals met with their evidence, delete the working plan, because a
    stale plan is worse than none, and end with a short status: the files, the counts, what is
    still open.

## Detailed references

- read `crop-and-identify.md` when you need the per-item identification loop and how it fails
- read `correction-sweep.md` when a correction has to reach several files

## Notes

- Every reply ends usable: it names the files, gives the headline counts and states the single
  thing you need from the user.
- No crop resolves a closed or opaque container: ask early instead of spending rounds on images.
- One clear recommendation beats a menu; the user can override it in a word.
