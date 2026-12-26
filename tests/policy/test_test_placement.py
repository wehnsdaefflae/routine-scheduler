"""A test is found from the module it tests: `tests/<package>/` and every directory below it mirror
`src/rsched/`, so a sub-folder exists only where the source has a sub-package of that name."""

from __future__ import annotations

import tree_index

#: Folders of `tests/` that hold a kind of test, not one package's tests.
BY_KIND = {"console", "deploy", "docs", "harness", "live", "policy", "seeds", "support", "ui"}


def test_every_package_folder_mirrors_a_source_package():
    folders = {p.parent.relative_to(tree_index.TESTS) for p in tree_index.py_files(tree_index.TESTS)}
    stray = sorted(f.as_posix() for f in folders
                   if f.parts and f.parts[0] not in BY_KIND
                   and not (tree_index.SRC / f / "__init__.py").is_file())
    assert not stray, (f"{stray} mirror no package of src/rsched: file the tests with the package "
                       "they test, and let file names carry any finer grouping")
