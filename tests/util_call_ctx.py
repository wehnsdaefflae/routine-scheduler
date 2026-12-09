"""A util-call context over a routines home, with the grants it is given."""

from __future__ import annotations


def _ctx(home, grants=None):
    from types import SimpleNamespace
    return SimpleNamespace(server=SimpleNamespace(libraries_home=home, sandbox="off", vm_isolation="off",
                                                 routine_token=""),
                           routine=SimpleNamespace(slug="demo", dir=home,
                                                   fs_read_roots=[],
                                                   fs_write_roots=[], connections={},
                                                   machines=[]),
                           grants=grants,
                           read_roots=list, write_roots=list,
                           granted_now=frozenset(), grant_args={},
                           count_util=lambda *a, **k: None,
                           note_compression=lambda metrics: None, aborted=lambda: False)
