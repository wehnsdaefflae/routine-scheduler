# Designs not yet built

Specs for work that is **decided but unbuilt**. Each entry states the problem from real
evidence, the shape, and the FIRST increment — enough that whoever picks it up is not
re-deriving it. An entry is deleted the moment it ships (its narration moves to the
subsystem doc it belongs to); an entry that stops being wanted is deleted too. Nothing here
describes current behaviour, so nothing here is a reference for how the system works today.

**Who builds from this file.** The `scheduler-builder` routine reads every `## ` heading here at
orient as one of the sources of its queue and deletes the entry in the commit that ships it.
`self-audit`, which keeps the item ledger, gives each entry an `in_progress` decision row whose
detail names this file as where it was decided, so the Items page can see it. Adding an entry
here is therefore an order, not a note: write one only for work that is actually decided, and
delete one the moment it stops being wanted. An OPEN QUESTION never goes here — only the builder
reads this file, so a "Decide: …" entry reached nobody who could answer it (five sat here from
2026-10-01 to 2026-11-05); ask it as a self-audit `D` row, which reaches the Decisions page, and
write the entry once it is answered (`tests/test_policy.py` refuses a question heading).
From 2026-08-26 to 2026-09-22 this file had no reader at all: five entries accumulated and
none was built, the oldest waiting thirty-three days through roughly a hundred and eighty
releases, because the builder's queue could not see it.

Started 2026-08-26 against 0.230.x, on the operator's order to clear the queued design
backlog. An entry headed by an item id answers that Messages-page finding; an entry
decided in conversation before any finding exists says so and carries none.

---

## Dependencies and the base image's Debian release (decided 2026-11-05)

The operator approved all four (2026-11-05), each building on its own:

- `psutil` — pid liveness with process create-time for the abort fallback (pid reuse).
- `filelock` — EVALUATE replacing `paths.file_lock` (which raises on timeout); adopt only for a net
  reduction in code and a gain in clarity, else record why not here and delete the line.
- `regex` — match-time limits for reminder patterns, so one catastrophic pattern cannot stall a
  hold check.
- Debian trixie for the three images (bookworm is in LTS) — at the next image refresh.

(`httpx2`, offered in the same question, waits until Starlette requires it.)

**`psutil` is DONE — provisioned in 0.641.0, imported in 0.682.0.** The operator's ordering held:
the lock-only half shipped first because the abort fallback is on the daemon's import path, the
three images were rebuilt, and the importer landed once the served container could import it
(verified rather than assumed). `rsched/pidident.py` reads a process's start time, the engine
records `pid_started` beside the pid, and `abort_process` refuses a pid the kernel has handed to
something else rather than SIGKILLing its group — with a missing stamp read as `unknown`, so
every run recorded earlier stays as abortable as it was. The `try: import psutil` fallback stays
refused on its merits: the abort path is the one place where "I cannot tell if that pid is the
process I think it is" must be trustworthy rather than hedged.

**`filelock` is NOT adopted** — evaluated: `paths.file_lock` yields False on timeout (a commit
proceeds best-effort) where `filelock` raises, so the wrapper that restores that costs the lines it
would save, on the daemon's import path. The reason lives in docs/contracts.md § Standards.

**Debian trixie is DONE in 0.702.0** — the engine, chrome and tor images (the desktop sidecar
already was); virtiofsd comes from Debian's package now, so the engine's crate build stage is gone.
The desktop GUEST stage stays its own release.

**What REMAINS — `regex`, its importer.** Provisioned (declared and locked) in 0.702.0, so the
image the next release is gated in carries it; the importer gives a reminder pattern a match-time
limit, so one catastrophic pattern cannot stall a hold check.
