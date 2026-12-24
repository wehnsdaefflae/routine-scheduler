"""The state digest's HISTORY tails, bounded in characters instead of in lines.

The four history tails (ledger, memory index, notes tail, last run result) were the bulk of the
digest, and each was capped in LINES — but a note line is a paragraph and a ledger entry a whole
run summary, so a line cap bounds the count, not the size.

A character bound is honest here because each tail is READABLE ON DEMAND (`state/notes.md`,
`LEDGER.md`, `.memory/INDEX.md`, `runs/<ts>/result.md`) and the marker names the file, so the
run gets the rest back in one read. NOT clipped, deliberately: the working plan, goals and
accounting, the finish-line block, and anything stating what the run must DO — contracts, not
history.
"""

from __future__ import annotations

from pathlib import Path

from rsched.runs import ledger

#: Characters of history any ONE tail may put in the digest — measured: roughly -39% of the
#: average digest while the median notes tail and last-run result still fit whole.
TAIL_BUDGET = 2_500

#: Below this a clip would save nothing worth the marker it costs.
MIN_BUDGET = 200


def clip(text: str, *, budget: int = TAIL_BUDGET, read_with: str = "") -> str:
    """`text`, shortened to `budget` characters on a LINE boundary, with an honest marker.

    The marker names how much was dropped and what to read for the whole — never a bare
    ellipsis. The HEAD is kept (it orients); callers wanting newest-last slice before clipping.
    """
    if budget < MIN_BUDGET or len(text) <= budget:
        return text
    kept = text[:budget]
    # a whole-line cut: a half-sentence reads as the engine having lost the rest
    if (nl := kept.rfind("\n")) > budget // 2:
        kept = kept[:nl]
    dropped = len(text) - len(kept)
    where = f" — {read_with} holds it whole" if read_with else ""
    return kept.rstrip() + f"\n[... {dropped:,} more characters clipped from this block{where}]"


def ledger_tail(routine_dir: Path, *, skip_run: str = "", max_lines: int = 30) -> str:
    """The LEDGER.md section of a run's state digest, or "" when there is nothing earlier to show.

    The newest entry is dropped when it is `skip_run`'s — the run whose `result.md` the digest
    already prints in full as "Last run result" — so the same summary is not paid for twice on
    every turn. What remains is the tail of the engine's entries, never the file's preamble: at
    most `max_lines` lines and `TAIL_BUDGET` characters, the NEWEST kept.
    """
    try:
        _pre, entries = ledger.split((routine_dir / ledger.FILE).read_text(encoding="utf-8"))
    except OSError:
        return ""
    if entries and skip_run and ledger.run_ts_of(entries[-1]) == skip_run:
        entries = entries[:-1]
    if not entries:
        return ""
    lines = "".join(entries).rstrip("\n").splitlines()
    cut = len(lines) > max_lines
    n = f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'}"
    head = (f"LEDGER — the engine's record of earlier runs, newest last ({n}"
            f"{', its tail' if cut else ''}; read_file {ledger.FILE}, older months in "
            f"{ledger.ARCHIVE_DIR}/):")
    body = "\n".join(lines[-max_lines:])
    if len(body) > TAIL_BUDGET:
        tail: list[str] = []
        size = 0
        for line in reversed(lines[-max_lines:]):
            if tail and size + len(line) + 1 > TAIL_BUDGET:
                break
            tail.append(line)
            size += len(line) + 1
        dropped = len(body) - size
        body = ("\n".join(reversed(tail))
                + f"\n[... {dropped:,} more characters of older entries clipped — "
                  f"read_file {ledger.FILE} for them]")
    return head + "\n" + body
