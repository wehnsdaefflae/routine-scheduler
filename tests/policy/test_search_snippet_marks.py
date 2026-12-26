"""The two characters around a hit's words are spelled once in the server and once in the console, which
would show them raw if they drifted."""

import tree_index
from rsched.readmodels.search.index import MARK_END, MARK_START


def test_the_search_box_splits_snippets_on_the_servers_own_marks():
    """The console cannot import them, so its spelling is read."""
    [js] = [text for path, text in tree_index.static_texts(".js").items()
            if path.endswith("components/chrome/search-box.js")]
    for name, mark in (("MARK_START", MARK_START), ("MARK_END", MARK_END)):
        assert f'const {name} = "\\u{ord(mark):04x}";' in js
