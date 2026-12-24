"""The CAUTIONS half of a routine's health payload — what the between-turn feed has been doing:
the reminders in force with this routine's tallies, and the rule assists that have fired with
theirs. Read from two engine-written stores under `state/`, which nothing else shows a person.

Kept apart from `run_health.py`, which buckets runs by recipe version: they ride one payload and
change for unrelated reasons. Degrades to empty rather than raising — a routine whose stores are
missing or hand-broken has nothing to show, not a broken page.
"""

from __future__ import annotations

from pathlib import Path

from rsched.config import ServerConfig
from rsched.library import library_reads
from rsched.reminders import assist_stats, curated, dead, liveset
from rsched.reminders import store as reminders_store


def cautions(server: ServerConfig, routine_dir: Path) -> dict:
    """`{reminders, labels, assists}` — every reminder in force with this routine's own tally,
    the outcome labels a tally is kept in, and every rule assist that has fired, most fires
    first. A caution that fires on every run and is labelled `could_not` every time is a bad
    pattern; this is the reading that shows it.
    """
    try:
        local, gstats = liveset.read_local(server.routines_home, routine_dir)
        shared = curated.load_global(server.reminders_home, gstats)
    except OSError:
        local, shared = [], []
    tallies = assist_stats.read(routine_dir)
    known = {a.key: a for a in library_reads.assists(server.rules_home)}
    rows = []
    for key, stats in sorted(tallies.items(), key=lambda kv: (-kv[1]["fires"], kv[0])):
        a = known.get(key)
        rows.append({"key": key, "fires": stats["fires"], "stats": stats,
                     "rule": a.rule if a else key.split(":")[0],
                     "moment": a.moment if a else "",
                     "payload": a.payload if a else "",
                     "predicate": a.predicate if a else "",
                     # a key with no live assist behind it is the interesting row, not a
                     # corrupt one: the rule was revised or unbound and the tally outlived it
                     "retired": a is None})
    return {"reminders": dead.decorate(routine_dir, [*local, *shared]),
            "labels": list(reminders_store.LABELS),
            "assists": rows}
