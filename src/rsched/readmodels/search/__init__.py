"""Instance-wide full-text search over the prose of both homes: an SQLite FTS5 index that is a
pure cache of the files, for the web layer alone (`web/fleet/api_search.py`).

`sources` says which files are searchable and what prose each holds, `schema` owns the database
file and its tables, `incremental` brings one file's rows up to date, `index` runs the refresh
passes and answers queries, and `maintainer` is the daemon's loop that keeps it warm.
"""

from .index import SearchIndex

__all__ = ["SearchIndex"]
