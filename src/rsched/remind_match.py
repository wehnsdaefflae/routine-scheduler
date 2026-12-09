"""Applying a reminder's model-authored pattern to a match target, bounded in size and time.

Every live reminder is tested against every action, so the one application of a pattern is the
place both bounds belong: a store that holds a bad pattern must not be able to break a run, nor
stall the hold check each of its turns passes.
"""

from __future__ import annotations

import regex

#: The match target is truncated before matching. Far above any real action string, so it
#: changes nothing a pattern can legitimately see.
MATCH_TARGET_CHARS = 2_000
#: The longest one pattern may spend on one match target. A bounded SUBJECT does not bound the
#: TIME — a pattern that backtracks catastrophically would stall every action's hold check — so
#: the match is cut off and the pattern reads as not firing.
MATCH_TIMEOUT_S = 0.05


def fires(pattern: str, target: str) -> bool:
    """Does `pattern` SEARCH `target`? False for a pattern that no longer compiles (the write
    gate already refused it once) and for one that runs past `MATCH_TIMEOUT_S`.
    """
    try:
        return bool(regex.search(pattern, target[:MATCH_TARGET_CHARS], timeout=MATCH_TIMEOUT_S))
    except (regex.error, TimeoutError):
        return False
