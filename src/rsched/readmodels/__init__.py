"""Read-models: derived views over the on-disk source of truth — never writers.

The disk (run dirs, transcripts, the workflow-usage stream) is the single source of
truth; everything in this package DERIVES a view from it on demand and caches ONLY
behind a stat fingerprint (`memo.memoized` — inode+mtime+size, so atomic rewrites and
appends always miss). Deleting any cache state must never lose data, and no read path here
writes anything. Two writers sit beside the view they serve: the summaries' read
watermark (`summaries.mark_read` / `mark_all_read`) and the persisted util-stats snapshot
(`util_stats.write_util_stats_snapshot`) — which has exactly ONE caller, the daemon's
`daemon/watches/util_stats_watch.py`, debounced on run events. Every engine used to call it at its
own run end, so each run paid for a fleet-wide view no engine reads. The FTS index
(`rsched.readmodels.search`) follows the same discipline with its own incremental machinery;
`rsched.runs.registry` is the catalog/run-index sibling.

Members: `surface` (the setup surface — what a routine still needs, joined from
`setup/nodes`' row vocabulary plus its `needs`, `routine` and
`capabilities` emitters), `remedies` (the same rows in words), `stats` (usage rollups),
`run_health` (recipe-version and time-window regression flags, each version's medians —
turns, volume and its PROCESS-OVERHEAD share, folded through `overhead_reading`'s own
admission so one stream is not read two ways), `health_cautions` (the same payload's other
half: the reminders in force and the rule assists that have fired, with their tallies),
`util_stats` (per-util reliability), `statemap` (phase graph + per-phase instrument
panel), `fileactivity` (per-file read/write counts), `claim_audit` (the execution
claims a run's own prose makes, each judged against its recorded invocations and outcomes —
supported, unsupported or UNCOVERED, never "it did not happen" — with the rejection chronology
the records hold), `subruntree` (the recursive child
tree), `items` (the system-maintenance index: findings, decisions, bug reports),
`summaries` (each routine's latest finish message, shaped as a fourth item type so the
Messages page can serve both), plus
the shared primitives `memo` (stat-fingerprint cache with single-flight misses: a
burst of identical requests computes once — plus `run_tree`, the one walk of a run's
nested child dirs that every run-scoped model and the search index read), `stamps` (the
one way two moments are compared — never as text), `library_reads` (the ONE memoized
reader of the library's parsed docs, util headers and whole-library lint), `usage_stream`
(the ONE parser of workflow-usage.jsonl, and its one fold from legs to runs) and
`health.stream` (the ONE parser of health-events.jsonl; `health.reads` is the fold behind
`/api/health/blocked`).
`web/decisions_read` (the open-decisions list behind `/api/questions`) follows the same
discipline from the web package.

The change family is the clearest case of the writer/reader split this package is about:
`measures/changes/contracts` SCORES the `expect` contracts a change declared, and the WRITER of
those contracts is `rsched/changecontracts.py` — outside this package, beside `health.log` and
`usage_stream`, because a read model may never be the thing that writes the record it reads.
"""
