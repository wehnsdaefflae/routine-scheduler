"""The console's typefaces are its OWN files: pinned, declared, and served as fonts."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from servers import authed_client, make_test_server

STATIC = Path(__file__).resolve().parents[2] / "static"
FONTS = STATIC / "fonts"


def _pins() -> dict[str, str]:
    table = (FONTS / "SOURCES.md").read_text(encoding="utf-8")
    return dict(re.findall(r"^\| (\S+\.woff2) \| ([0-9a-f]{64}) \|$", table, flags=re.MULTILINE))


def test_every_face_is_pinned_by_its_sha256():
    """A face file that changed without its pin changing is a face nobody reviewed."""
    pins = _pins()
    files = sorted(p.name for p in FONTS.glob("*.woff2"))
    assert files, "no bundled faces found — the fonts dir moved"
    assert sorted(pins) == files, "SOURCES.md must pin exactly the faces on disk"
    for name in files:
        assert hashlib.sha256((FONTS / name).read_bytes()).hexdigest() == pins[name], name


def test_fonts_css_declares_only_bundled_faces_and_index_loads_it_first():
    """Every `@font-face` src is a file in static/fonts, and the stylesheet loads before base.css,
    whose --f-* tokens name these families."""
    css = (STATIC / "styles" / "fonts.css").read_text(encoding="utf-8")
    urls = re.findall(r"url\(\"?/static/fonts/([^\")]+)\"?\)", css)
    assert urls, "fonts.css declares no face"
    assert all((FONTS / u).is_file() for u in urls), urls
    index = (STATIC / "index.html").read_text(encoding="utf-8")
    assert index.index("/static/styles/fonts.css") < index.index("/static/styles/base.css")


@pytest.fixture
def client(tmp_path):
    with authed_client(make_test_server(tmp_path)) as c:
        yield c


def test_a_face_is_served_as_a_font(client):
    """The engine image's mime table has no woff2 entry; a face served as anything but a font is
    one a strict browser refuses."""
    name = min(_pins())
    r = client.get(f"/static/fonts/{name}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "font/woff2"
