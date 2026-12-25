"""The util catalog's own verbs: every name the vocabulary reserves has an answer."""

from __future__ import annotations

from rsched.core.actionkinds import PSEUDO_UTILS
from rsched.engine.actions import utilcall


def test_every_reserved_util_name_is_answered_from_the_catalog():
    """`PSEUDO_UTILS` is what the validator and the capability layer treat as a catalog verb, and
    `utilcall` answers each from the live catalog before the library is consulted. A name in
    one table and not the other would either run a library util under a reserved name or
    report a reserved name as a missing util.
    """
    assert tuple(utilcall._CATALOG_VERBS) == PSEUDO_UTILS
