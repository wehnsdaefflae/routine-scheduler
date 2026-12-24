"""The seed library's settings patterns, as the tests that read them load them."""

from __future__ import annotations

from rsched.settings import patterns

SEED = __import__("pathlib").Path(__file__).resolve().parents[1] / "library-seed"


def _seed_patterns() -> list[dict]:
    return patterns.list_all(SEED)
