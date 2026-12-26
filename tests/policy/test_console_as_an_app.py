"""What the console's static files must agree on for it to work as an installed app with pushes. The
browser reads each file on its own, so a drift between two of them fails silently.
"""

from __future__ import annotations

import json
import re

from tree_index import STATIC


def _text(rel: str) -> str:
    return (STATIC / rel).read_text(encoding="utf-8")


def test_the_installed_app_opens_on_the_consoles_own_ground():
    """The title bar and the launch splash come from the manifest, a tab's colour from index.html:
    both are the dark half of `--deck`, the colour `body` is painted with."""
    deck = re.search(r"--deck:\s*light-dark\(#[0-9a-f]{6},\s*(#[0-9a-f]{6})\)",
                     _text("styles/tokens.css"))
    assert deck, "tokens.css no longer declares --deck as light-dark(light, dark)"
    manifest = json.loads(_text("manifest.webmanifest"))
    assert manifest["theme_color"] == manifest["background_color"] == deck.group(1)
    html = _text("index.html")
    assert f'<meta name="theme-color" content="{deck.group(1)}">' in html
    # the standard spelling beside the apple one, which iOS still needs for its status bar
    assert '<meta name="mobile-web-app-capable" content="yes">' in html


def test_the_service_worker_reads_the_token_where_the_console_writes_it():
    """A classic worker can neither import nor read localStorage, so both files spell the cache's
    name and key. Changed in one alone, a rotated subscription is never re-registered and the only
    symptom is notifications that stop."""
    for literal in ('"rsched-auth"', '"/__auth_token"'):
        assert literal in _text("data/auth.js"), literal
        assert literal in _text("sw.js"), literal


def test_the_console_reports_presence_only_from_the_foreground():
    """A tab left open on another desktop is not a person looking at it, and only the client knows:
    a beat from the background would hold every push back."""
    beat = _text("data/push.js")
    assert "/api/push/present" in beat
    assert "if (document.hidden) return;" in beat
    assert "visibilitychange" in beat
