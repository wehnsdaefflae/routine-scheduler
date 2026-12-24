"""What a routine's run gate has actually DONE — how often each check answered "no work". A fire
is skipped only when EVERY check answers "no work", so a check that answered "work" every time
it was asked has never let a fire skip: while it stands the gate costs its seconds and saves
nothing.

Read off `runs/<ts>/gate.json` over the last `WINDOW` JUDGED fires. A check the last run wrote is
counted apart: its ids are that run's own and change with every gate, so a per-id rate across
them would mean nothing — what they get is their own skip count.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.runs.gate_history import verdict

#: How many judged fires a reading spans, and how many asks a check needs before "it always
#: answered work" is a finding rather than an anecdote.
WINDOW = 20
MIN_ASKS = 5
#: How many of a check's last asks must ALL have been unreadable before that is a finding
#: rather than one bad morning. Lower than MIN_ASKS on purpose: "it always found work" is a
#: judgement about a working check, "it could not be read at all" names a broken one.
MIN_UNKNOWN_ASKS = 3

_RUN_DIR = re.compile(r"\d{8}-\d{6}")


def _verdicts(routine_dir: Path) -> tuple[list[dict], int]:
    """The last WINDOW JUDGED verdicts, and how many fires ERRORED over the same span.

    An `error` decided nothing — the gate exceeded its deadline or was cancelled, so it asked
    no check at all — and a bypass likewise: neither is in the judged window. An error is not
    an ordinary admitted fire either (a gate that asked and found work), so it is COUNTED, in
    its own column, over the fires the window walked.
    """
    runs = Path(routine_dir) / "runs"
    if not runs.is_dir():
        return [], 0
    out: list[dict] = []
    errored = 0
    for run_dir in sorted((p for p in runs.iterdir() if _RUN_DIR.fullmatch(p.name)),
                          reverse=True):
        v = verdict(run_dir)
        if not v:
            continue
        if v["decision"] == "error":
            errored += 1
        elif v["decision"] in ("run", "skip"):
            out.append(v)
            if len(out) == WINDOW:
                break
    return out, errored


def reading(routine_dir: Path) -> dict:
    """`{judged, skipped, before_checks, errored, run_written: {fires, skipped}, checks,
    never_idle, always_unknown, last_source, last_rejected}` — the last two from the newest fire
    whose checks were asked.

    `before_checks` counts fires a built-in reason or the baseline admitted with no check
    asked, and `errored` fires whose gate decided nothing at all (a deadline, a cancellation).
    `checks` is one row per ROUTINE check asked in the window, `{id, kind, asked, work, unknown,
    last}` (`last` the newest reason it gave); `never_idle` is the subset asked at least
    `MIN_ASKS` times that answered work every time — never the `max_quiet` backstop, whose
    "no work" is the normal answer and whose "work" is the one it exists to give, and never one
    that was merely UNREADABLE every time, which is `always_unknown` and wants the opposite
    remedy.
    """
    rows: dict[tuple[str, str], dict] = {}
    judged = skipped = before = run_fires = run_skips = 0
    last: dict = {}
    verdicts, errored = _verdicts(routine_dir)
    for v in verdicts:
        if not last and v["source"]:
            last = v                         # the newest fire whose checks were asked
        judged += 1
        skipped += v["decision"] == "skip"
        if not v["checks"]:
            before += 1
            continue
        if v["source"] == "run":
            run_fires += 1
            run_skips += v["decision"] == "skip"
            continue
        for c in v["checks"]:
            row = rows.setdefault((c["id"], c["kind"]), {
                "id": c["id"], "kind": c["kind"], "asked": 0, "work": 0, "unknown": 0,
                "last": c["reason"]})
            row["asked"] += 1
            row["work"] += bool(c["work"])
            row["unknown"] += bool(c.get("unknown"))
    checks = list(rows.values())
    never_idle = [c for c in checks if c["kind"] != "max_quiet"
                  and c["asked"] >= MIN_ASKS and c["work"] == c["asked"]]
    # A check NONE of whose last asks could be answered is a BROKEN check, not a busy one. It
    # reads as "work" on every ask, so it is a `never_idle` candidate too — and the remedy is
    # the opposite one (fix or drop the query, rather than narrow it), so it is reported apart
    # and `never_idle` leaves it alone.
    always_unknown = [c for c in checks if c["asked"] >= MIN_UNKNOWN_ASKS
                      and c["unknown"] == c["asked"]]
    unreadable = {(c["id"], c["kind"]) for c in always_unknown}
    never_idle = [c for c in never_idle if (c["id"], c["kind"]) not in unreadable]
    return {"judged": judged, "skipped": skipped, "before_checks": before, "errored": errored,
            "run_written": {"fires": run_fires, "skipped": run_skips},
            "checks": checks, "never_idle": never_idle, "always_unknown": always_unknown,
            "last_source": last.get("source", ""), "last_rejected": last.get("rejected", "")}
