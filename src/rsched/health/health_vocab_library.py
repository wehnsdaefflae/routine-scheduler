"""The LIBRARY family of the health stream's vocabulary — what goes wrong with the live library
itself, with what each event means.

Split out of `src/rsched/health/health_vocab.py`, which prescribes this seam: a list in a docstring
cannot be split, a tuple can, so a family that outgrows that file moves to a module of its own
and is JOINED there. The live library is a distinct subject (`src/rsched/library/library_docs.py`,
`src/rsched/library/bootstrap.py`, `src/rsched/daemon/watches/library_watch.py`) and the LANE family
moved the same way (`src/rsched/health/health_vocab_lanes.py`). `EVENTS` below is joined into
`health_vocab.EVENTS`, which stays the ONE list every reader of `.control/health-events.jsonl`
filters on — nothing reads this tuple on its own, and `tests/test_health_events.py` still checks the
joined result against the real call sites in both directions.

What each event MEANS, one paragraph per event (the payload keys it carries are named there):

library_doc_unreadable: a document in the live library no longer parses — a workflow pattern
whose Python is invalid, so everything materialized from it fails (`daemon/library_watch`,
`docs` how many, the detail naming each file and its first problem). The boot seeder restores
only a MISSING seed doc, so a corrupted one stays corrupted and silently: a kind-rename
migration once rewrote prose words inside three patterns' import lists, and `converse.py` is
the one every conversation is materialized from — `POST /api/conversations` answered a bare
500 for a day and a half and no row anywhere said why. One row per library HEAD while it is
broken (the watcher's own marker latches it), so a restart does not re-file what still stands.

child_recipe_unavailable: a child run asked for a library workflow pattern that could not be
materialized, so it got the BUILTIN fallback instead (`engine/childrun.materialize_to_disk`,
`recipe` the pattern asked for, the detail naming it and the exception). The child still runs,
and the degrade was only ever a one-line aside in the parent's observation: a routine that
asked for a specialised harness gets the generic one and nothing fails. Since one unparseable
pattern degrades every spawn that names it — fleet-wide and silently, for as long as the
library stays broken — the drop is recorded where the fleet's incidents are read.

seed_declarations_stale: a live library doc's engine-read DECLARATIONS no longer match the
seed's (`rsched/library/seed_declarations.py`, read at every boot after the seed syncs). routine and
run_id are empty: an instance fact. Carries `docs` (how many rows) and `keys` (the declaration
keys involved); the detail names every doc and key with which direction it diverged — `stale`
(both declare it, the values differ) or `missing` (the seed declares it, the live copy does
not). The file sync is add-only by design, because these documents are user-editable and an
overwrite would discard an operator's edit — right for PROSE and wrong for the frontmatter keys
the engine reads by name, which are a contract with the engine rather than his text. Nothing is
overwritten on this reading and no policy changes: it answers the question nobody could answer,
how many declarations the engine is obeying against the seed's intent. What it would have caught
on the day it shipped instead of six releases later: a rule declaring assists in the seed while
the live copy declared none, so three wired hook points fired against ZERO candidates — and a
green gate cannot see that, because the assists suite reads the seed directory and never the
live library. An `extra` declaration (live has it, the seed does not) is deliberately NOT a
divergence: an operator or the per-entry sync may legitimately add one. Standing condition, so
its writer latches it to one row a day per instance (`health_cooldown.filed_within`) — without
that, a stream measured elsewhere showed restarts multiplying one day's fact four times over.
"""

from __future__ import annotations

#: The library family's event names, joined into `health_vocab.EVENTS` — read through the module
#: (`from . import health_vocab_library`) rather than imported by value, so the ONE vocabulary a
#: reader filters on stays the joined tuple there.
EVENTS: tuple[str, ...] = (
    "library_doc_unreadable",
    "child_recipe_unavailable",
    "seed_declarations_stale",
)
