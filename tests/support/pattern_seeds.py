"""The seed library's settings patterns, as the tests that read them load them."""

from __future__ import annotations

from pathlib import Path

from rsched.settings import patterns

SEED = Path(__file__).resolve().parents[2] / "library-seed"


def seed_patterns() -> list[dict]:
    return patterns.list_all(SEED)


# The names these builders had; an importer still using one moves to the name on the right.
_seed_patterns = seed_patterns
