"""Reading the connection store the way a test wants to: one record, by provider and account."""

from __future__ import annotations

from rsched.connections import store
from rsched.connections.store import Connection


def one_connection(provider: str, account: str) -> Connection | None:
    """One record, read fresh — over the public `load_connections`.

    The store itself exposes no single-record reader, and should not: every production read is
    either the whole map (the refresh pass, the listings) or `tokens_for_routine`. A reader
    whose only callers are tests is a seam nothing holds, so it lives here, where its one
    audience is.
    """
    return store.load_connections().get(f"{provider}:{account}")
