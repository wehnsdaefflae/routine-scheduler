"""Instance-wide full-text search: the header search box's backend, over the index in
`readmodels/search`. Each hit names its home, routine, run and turn, so the client can group
results and deep-link into the view that holds them.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, HTTPException, Request

from rsched.readmodels.search import SearchIndex

router = APIRouter(tags=["search"])

#: The query-time freshness top-up: long enough to fold in a routine's latest run, short enough
#: that a search over a cold index still answers promptly. The maintainer drains the rest.
QUERY_REFRESH_BUDGET_S = 2.0


@router.get("/search")
def search(request: Request, q: str = "", limit: int = 50) -> dict:
    """Ranked full-text hits. `index.pending` > 0 means the index is still catching up, so the
    results are valid but may be incomplete; `index.refreshing` means the maintainer was
    mid-pass and this query skipped its own top-up rather than wait.

    A query that cannot be searched is a 400. An sqlite OperationalError is a lock or a busy
    timeout, never query syntax, so it is a 503 to retry.
    """
    index: SearchIndex = request.app.state.search
    if not q.strip():
        raise HTTPException(400, "empty query — pass ?q=<terms>")
    try:
        stats = index.refresh(budget_s=QUERY_REFRESH_BUDGET_S, wait=False)
        hits = index.search(q, limit=limit)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except sqlite3.OperationalError as exc:
        raise HTTPException(503, f"the search index is busy ({exc}) — try again in a "
                                 "moment") from exc
    return {"hits": hits, "index": stats}
