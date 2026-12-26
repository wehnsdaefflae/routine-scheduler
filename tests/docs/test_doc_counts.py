"""CLAUDE.md's written-out vocabulary of transcript events is the tuple the engine writes from. The
counts the guides under docs/ state are test_doc_claims.py's."""

import re
from pathlib import Path

from rsched.runs.transcript import EVENT_TYPES

ROOT = Path(__file__).resolve().parents[2]
CLAUDE = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")

#: The vocabulary block: its inline list, then the count in parentheses that summarises it.
_EVENTS_BLOCK = re.compile(r"\*\*Transcript events\*\*.*?\((\d+)\s+—", re.DOTALL)


def test_claude_md_names_every_transcript_event_type() -> None:
    """The missing name is the defect; the count is only how a reader notices."""
    missing = [t for t in EVENT_TYPES if t not in CLAUDE]
    assert not missing, (
        "CLAUDE.md's Transcript-events vocabulary omits event types the engine writes: "
        f"{missing}. Extend the doc with the tuple."
    )


def test_claude_md_event_count_matches_the_tuple() -> None:
    match = _EVENTS_BLOCK.search(CLAUDE)
    assert match, "CLAUDE.md's **Transcript events** block no longer states a count in parentheses"
    assert int(match.group(1)) == len(EVENT_TYPES), (
        f"CLAUDE.md says ({match.group(1)} …) transcript event types; "
        f"transcript.EVENT_TYPES holds {len(EVENT_TYPES)}"
    )
