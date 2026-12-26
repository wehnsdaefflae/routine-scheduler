"""A file the console fetched opens in a tab through one module, `components/files/blob-tab.js`,
which wraps what a run wrote in a sandbox: a blob URL opened anywhere else would run that file in the
console's own origin, beside its token."""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "static"
BLOB_TAB = "components/files/blob-tab.js"


def _modules(pattern: str) -> set[str]:
    """The `static/` modules whose code matches `pattern`, comment lines left out."""
    found = re.compile(pattern)
    return {str(p.relative_to(STATIC)) for p in STATIC.rglob("*.js")
            if any(found.search(line) for line in p.read_text(encoding="utf-8").splitlines()
                   if not line.lstrip().startswith(("//", "*", "/*")))}


def test_an_object_url_is_minted_in_two_places():
    """The authorised fetch mints one, and the tab opener wraps it."""
    assert _modules(r"createObjectURL\(") == {"data/api.js", BLOB_TAB}


def test_whoever_opens_a_fetched_file_in_a_tab_takes_the_shared_opener():
    """The only other tabs the console opens are addresses, never a file it fetched."""
    fetching = _modules(r"\bapiBlobUrl\(") - {"data/api.js"}
    assert BLOB_TAB in fetching
    opening = fetching & _modules(r"""_blank|window\.open\(""")
    through = _modules(r"import .*components/files/blob-tab\.js") | {BLOB_TAB}
    assert opening <= through, f"opens a fetched file by itself: {sorted(opening - through)}"
    assert not fetching & _modules(r"window\.open\(")
