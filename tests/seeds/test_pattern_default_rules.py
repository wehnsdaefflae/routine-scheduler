"""Every shipped pattern carries the DEFAULT rules, so following one never costs a rule."""
from __future__ import annotations

from pattern_seeds import SEED, seed_patterns
from rsched.config.base import DEFAULT_RULES
from rsched.library import docs


def test_every_shipped_pattern_carries_every_default_rule():
    for p in seed_patterns():
        missing = [r for r in DEFAULT_RULES if r not in p["settings"]["rules"]]
        assert not missing, (
            f"pattern {p['slug']!r} omits default rule(s) {missing} — a pattern's rules list "
            f"REPLACES the defaults, so every routine created while following it loses them")


def test_the_defaults_are_all_rules_the_seed_library_actually_ships():
    """Creation drops a default the library has no document for, so it would reach no routine."""
    shipped = set(docs.slugs(SEED / "rules"))
    assert not [r for r in DEFAULT_RULES if r not in shipped]
