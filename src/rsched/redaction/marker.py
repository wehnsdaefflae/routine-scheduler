"""What stands in a record where a credential value was, and how short a value may be before
it is left alone — ONE vocabulary for every seam that screens, so a reader meets the same
string whether a command printed the value, carried it, or a file held it.
"""
from __future__ import annotations

#: The shortest credential VALUE any seam redacts or matches. A shorter one is too likely to
#: be an ordinary word or number: masking every "true" or "8080" would corrupt a record
#: without protecting anything a guess could not reach.
REDACT_MIN_CHARS = 8


def redaction(name: str) -> str:
    """The marker written in place of the credential stored under `name`."""
    return f"[secret {name} redacted]"
