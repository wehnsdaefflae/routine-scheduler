"""The console's files as the browser first asks for them: the two asset trees, and the three
files served from the root. Unauthenticated, because the page has to load before it can hold a
token; everything it then reads is under `/api`.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

_CHECKOUT = Path(__file__).resolve().parents[4]

STATIC_DIR = _CHECKOUT / "static"
#: Vendored third-party browser code, pinned by sha256 in `vendor/SOURCES.md`. A sibling of
#: `static/` rather than a directory inside it: only the sandboxed live-artifact frame loads from
#: here, and keeping the two trees apart is what makes that checkable.
VENDOR_DIR = _CHECKOUT / "vendor"

router = APIRouter()


@router.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@router.get("/sw.js", include_in_schema=False)
def service_worker() -> FileResponse:
    """From the root, not `/static/`, so the worker's scope covers the whole console."""
    return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript")


@router.get("/manifest.webmanifest", include_in_schema=False)
def web_manifest() -> FileResponse:
    """From the root, so an installed console's scope covers all of it. The manifest is what lets
    a phone add the console to its home screen, which iOS Safari requires before Web Push.
    """
    return FileResponse(STATIC_DIR / "manifest.webmanifest",
                        media_type="application/manifest+json")
