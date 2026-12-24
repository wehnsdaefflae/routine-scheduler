"""Instance-wide full-text search: SQLite FTS5 over the prose of both homes.

Three modules, one seam each: `sources` (which files are indexed and what searchable docs
come out of them), `incremental` (what one file already has indexed and what is new — a grown
transcript is appended to from its byte offset, anything else re-extracted whole), `index`
(the sqlite cache — fingerprinted incremental refresh + the ranked-hit query). The web layer
(`web/fleet/api_search.py`) is the only consumer.
"""

from .index import DB_NAME, MARK_END, MARK_START, SearchIndex
from .sources import DOC_KINDS

__all__ = ["DB_NAME", "DOC_KINDS", "MARK_END", "MARK_START", "SearchIndex"]
