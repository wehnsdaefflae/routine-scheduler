"""The NAMES of the engine-owned entries of a routine dir that `sealtable` seals.

A leaf that imports nothing: the modules that WRITE these entries sit above the table and are
reached by the table's own imports, so they read their name here and the table reads the same
one — a rename cannot leave a gate enforcing yesterday's path.
"""

from __future__ import annotations

FINISH_LINE_FILE = "state/finish-line.json"
OBLIGATIONS_FILE = "state/obligations.json"
LEDGER_FILE = "LEDGER.md"
LEDGER_ARCHIVE_DIR = ".ledger"
OUTPUTS_DIR = ".util_outputs"
DOC_CACHE_DIR = ".doc_cache"
