"""What a routine's run gate has actually DONE — how often each check answered "no work". A fire
is skipped only when EVERY check answers "no work", so a check that answered "work" every time
it was asked has never let a fire skip: while it stands the gate costs its seconds and saves
nothing.

Read off `runs/<ts>/gate.json` over the last `WINDOW` JUDGED fires. A check a RUN wrote is counted
apart, under `run_written`, and never mixed with the routine's own: its ids are that run's own and
change from gate to gate, so a rate across the window would be read against fires the check never
saw. Apart is not unread — a written gate is what the digest asks every run to write, so it gets
the same three readings against its own fire count.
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
#: How much of the gate's own deadline one check may spend before it is worth saying. A
#: FRACTION, not a count of seconds: deadlines in this fleet run from 1 s to 300 s, so any
#: fixed figure is either silent on the short ones or shouts on the long ones. Half the
#: deadline leaves a check one doubling of its own cost before the fire is lost unjudged.
NEAR_DEADLINE = 0.5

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


def near_deadline(checks: list[dict], timeout_s: float) -> list[dict]:
    """The rows of `checks` whose SLOWEST ask spent `NEAR_DEADLINE` of the gate's deadline.

    The one definition of "near deadline", so the setup surface and the digest cannot drift
    apart on it. Judged on `slowest`, not on an average: the gate is lost by its worst ask,
    and an average over 20 fires hides the one that will.

    A check with no timing at all (`slowest` None — every record of it predates the kit timing
    its checks) is not named: nothing was measured, and a finding without a measurement behind
    it is a guess. A deadline of zero or less names no fraction and so claims nothing.
    """
    if timeout_s <= 0:
        return []
    return [c for c in checks
            if c.get("slowest") is not None and c["slowest"] >= NEAR_DEADLINE * timeout_s]


def _accumulate(rows: dict[tuple[str, str], dict], checks: list[dict]) -> None:
    """Fold one fire's checks into `rows`, one row per (id, kind)."""
    for c in checks:
        row = rows.setdefault((c["id"], c["kind"]), {
            "id": c["id"], "kind": c["kind"], "asked": 0, "work": 0, "unknown": 0,
            "slowest": None, "last": c["reason"]})
        row["asked"] += 1
        row["work"] += bool(c["work"])
        row["unknown"] += bool(c.get("unknown"))
        # the WORST ask, not the mean: one ask over the deadline loses that fire whatever
        # the other nineteen cost
        if (took := c.get("elapsed_s")) is not None:
            row["slowest"] = took if row["slowest"] is None else max(row["slowest"], took)


def _findings(checks: list[dict]) -> tuple[list[dict], list[dict]]:
    """`(never_idle, always_unknown)` over one set of rows.

    A check NONE of whose last asks could be answered is a BROKEN check, not a busy one. It
    reads as "work" on every ask, so it is a `never_idle` candidate too — and the remedy is the
    opposite one (fix or drop the query, rather than narrow it), so it is reported apart and
    `never_idle` leaves it alone.
    """
    never_idle = [c for c in checks if c["kind"] != "max_quiet"
                  and c["asked"] >= MIN_ASKS and c["work"] == c["asked"]]
    always_unknown = [c for c in checks if c["asked"] >= MIN_UNKNOWN_ASKS
                      and c["unknown"] == c["asked"]]
    unreadable = {(c["id"], c["kind"]) for c in always_unknown}
    return [c for c in never_idle if (c["id"], c["kind"]) not in unreadable], always_unknown


def reading(routine_dir: Path) -> dict:
    """`{judged, skipped, before_checks, errored, run_written: {fires, skipped, checks,
    never_idle, always_unknown}, checks, never_idle, always_unknown, last_source,
    last_rejected}` — the last two from the newest fire whose checks were asked.

    `before_checks` counts fires a built-in reason or the baseline admitted with no check
    asked, and `errored` fires whose gate decided nothing at all (a deadline, a cancellation).
    `checks` is one row per ROUTINE check asked in the window, `{id, kind, asked, work, unknown,
    slowest, last}` (`last` the newest reason it gave, `slowest` the most seconds any one ask of
    it cost, None where no record of it was timed — what `near_deadline` judges, with the
    caller's own `timeout_s`, which this reading does not know); `never_idle` is the subset
    asked at least
    `MIN_ASKS` times that answered work every time — never the `max_quiet` backstop, whose
    "no work" is the normal answer and whose "work" is the one it exists to give, and never one
    that was merely UNREADABLE every time, which is `always_unknown` and wants the opposite
    remedy.

    A gate a RUN wrote gets the same three readings, under `run_written`, and never mixes with
    the routine's own: a check that never idles costs just as much there, and a written gate is
    the mechanism the digest asks every run to use, so a diagnosis blind to it is blind where it
    is most asked for. Its rows are read against `run_written["fires"]`, not against `judged`:
    a run writes its own checks, so a row's `asked` says on how many of those fires that check
    existed at all, and "answered work on all its asks" means less where it was asked twice.
    """
    rows: dict[tuple[str, str], dict] = {}
    written_rows: dict[tuple[str, str], dict] = {}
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
        written = v["source"] == "run"
        if written:
            run_fires += 1
            run_skips += v["decision"] == "skip"
        _accumulate(written_rows if written else rows, v["checks"])
    checks = list(rows.values())
    written = list(written_rows.values())
    never_idle, always_unknown = _findings(checks)
    written_never_idle, written_always_unknown = _findings(written)
    return {"judged": judged, "skipped": skipped, "before_checks": before, "errored": errored,
            "run_written": {"fires": run_fires, "skipped": run_skips,
                            "checks": written, "never_idle": written_never_idle,
                            "always_unknown": written_always_unknown},
            "checks": checks, "never_idle": never_idle, "always_unknown": always_unknown,
            "last_source": last.get("source", ""), "last_rejected": last.get("rejected", "")}
