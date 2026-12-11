"""A util-call context over a routines home, with the grants it is given — and the ONE server
half every such stand-in is built from. The engine's per-call env reads (`_llm_env`,
`_decision_env`, `_machine_env`) are unhedged, so a stand-in owes every field a real config
declares; a hand-written namespace cannot owe that, because the list drifts the moment a field
is added. `_server` answers with a real `ServerConfig`, which has them all by construction.
"""

from __future__ import annotations


def _server(home, **over):
    """The server half of any util-call stand-in: a REAL config, sandboxing off for speed.

    `routines_home` defaults INTO the caller's temp tree, never to the live `~/routines` a
    real config would resolve — a stand-in may not reach the operator's own home.
    """
    from rsched.config import ServerConfig

    over.setdefault("routines_home", home)
    return ServerConfig(libraries_home=home, sandbox="off", vm_isolation="off", **over)


def _ctx(home, grants=None):
    from types import SimpleNamespace
    return SimpleNamespace(server=_server(home),
                           routine=SimpleNamespace(slug="demo", dir=home,
                                                   fs_read_roots=[],
                                                   fs_write_roots=[], connections={},
                                                   machines=[]),
                           grants=grants,
                           read_roots=list, write_roots=list,
                           granted_now=frozenset(), grant_args={},
                           count_util=lambda *a, **k: None,
                           note_compression=lambda metrics: None, aborted=lambda: False)
