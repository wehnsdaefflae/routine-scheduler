"""The CAUTIONS half of a routine's health payload — what the between-turn feed has been doing.

Split out of `measures/run_health.py`, which measures something else entirely: that module
buckets runs by the recipe version that produced them and flags regressions, while this one reads
two engine-written stores — the reminders in force with their tallies, and the rule assists that
have fired with theirs. They ride one payload because they answer one question on one page (is
this routine's behaviour getting better or worse, and what changed), but they are read and
changed separately, which is the seam: a new reminder field touches nothing here that buckets a
run, and a new per-version median touches nothing here that reads a tally.

Degrades to empty rather than raising: this rides the health payload, and a routine whose stores
are missing or hand-broken is a routine with nothing to show, not a broken page.
"""

from __future__ import annotations

from pathlib import Path

from rsched.config import ServerConfig
from rsched.library import library_reads


def cautions(server: ServerConfig, routine_dir: Path) -> dict:
    """What the between-turn feed has actually been doing here: every reminder in force with
    this routine's own tally, and every rule assist that has fired, with its own tally too.

    These two stores are the feature's only evidence and they were WRITE-ONLY from the
    console — engine-written JSON under `state/`, read by nothing a person opens. A caution
    that fires on every run and is labelled `could_not` every time is a bad pattern, and
    reviewing precision is the whole reason the tallies are kept; without a surface, the
    review had to be done by reading files over ssh.
    """
    from rsched.reminders import assist_stats, remind_dead, reminderread
    from rsched.reminders import reminders as reminders_mod
    try:        # D152: LOCAL definitions served from the hook stream, tallies from the store
        local, gstats = reminderread.read_local(server.routines_home, routine_dir)
        shared = reminders_mod.load_global(server.reminders_home, gstats)
    except OSError:
        local, shared = [], []
    # the four outcome labels beside `fires`, in the field names a reminder's tally keeps
    # (D239): at the turn-costing `hold` rung a bare count cannot say what the turn bought
    tallies = assist_stats.read(routine_dir)
    known = {a.key: a for a in library_reads.assists(server.rules_home)}
    rows = []
    for key, stats in sorted(tallies.items(), key=lambda kv: (-kv[1]["fires"], kv[0])):
        a, n = known.get(key), stats["fires"]
        rows.append({"key": key, "fires": n, "stats": stats,
                     "rule": a.rule if a else key.split(":")[0],
                     "moment": a.moment if a else "",
                     "payload": a.payload if a else "",
                     "predicate": a.predicate if a else "",
                     # A key with no live assist behind it is the interesting row, not a
                     # corrupt one: the rule was revised or unbound and the tally outlived it.
                     "retired": a is None})
    return {"reminders": remind_dead.decorate(routine_dir, [*local, *shared]),  # D231 annotation
            "labels": list(reminders_mod.LABELS),
            "assists": rows}
