"""The module that reads migration markers declares none: a comment there quoting one, date and all,
would come back as the due-soon row the module exists to clear."""

from pathlib import Path

from rsched.core import migration_markers


def test_the_marker_grammar_module_declares_no_marker_of_its_own():
    """Read by its own grammar."""
    own = Path(migration_markers.__file__)
    assert migration_markers.declarations([own]) == []
