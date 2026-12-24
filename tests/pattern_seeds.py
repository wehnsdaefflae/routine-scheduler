"""The seed library's settings patterns, as the tests that read them load them."""

from __future__ import annotations

from rsched.library.patterns import store

SEED = __import__("pathlib").Path(__file__).resolve().parents[1] / "library-seed"


def _seed_patterns() -> list[dict]:
    return store.list_all(SEED)
