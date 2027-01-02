"""The state digest's HISTORY tails, bounded in characters as well as in lines — and the HOME of
the bounded-history `clip`: the shape every clip marker in this engine follows (how much was
dropped, and where the whole lives, naming only routes that exist). `tests/policy/
test_clip_markers.py` holds the inventory of every module that writes one.

A line cap bounds the count, not the size: a note line is a paragraph and a ledger entry a whole
run summary. A character bound is honest here because every tail is READABLE ON DEMAND
(`state/notes.md`, `LEDGER.md`, `.memory/INDEX.md`, `runs/<ts>/result.md`) and the marker names
the file that holds the rest. Never clipped: the working plan, the goals and accounting, the
finish-line block — anything stating what the run must DO is a contract, not history.
"""

from __future__ import annotations

from pathlib import Path

from rsched.runs import ledger

#: Characters of history any ONE tail may put in the digest: an ordinary notes tail and
#: last-run result still fit whole under it.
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


def newest_within(lines: list[str], budget: int) -> tuple[list[str], int]:
    """The NEWEST of `lines` that fit `budget` characters, in their order, and their size.

    At least one line is kept whatever its length: a tail that shows nothing reads as no history.
    """
    kept: list[str] = []
    size = 0
    for line in reversed(lines):
        if kept and size + len(line) + 1 > budget:
            break
        kept.append(line)
        size += len(line) + 1
    return kept[::-1], size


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
        kept, size = newest_within(lines[-max_lines:], TAIL_BUDGET)
        body = ("\n".join(kept)
                + f"\n[... {len(body) - size:,} more characters of older entries clipped — "
                  f"read_file {ledger.FILE} for them]")
    return head + "\n" + body
