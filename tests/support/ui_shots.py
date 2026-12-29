"""Write a browser page at desktop and phone width when a caller asks for shots.

Nothing in the suite reads `RSCHED_UI_SHOTS`, so a candidate that wants a page LOOKED AT has to
ask for it from outside; the uitest container's carried_env allow-list passes the prefix. Unset,
this costs one dict lookup and writes nothing, so a test may call it unconditionally.
"""

from __future__ import annotations

import os
from pathlib import Path

#: the widths every shot is taken at: a desk and the narrowest phone the console supports.
WIDTHS = (("desktop", 1280), ("phone", 390))


def shoot(page, name: str) -> None:
    """Write `<name>-desktop.png` and `<name>-phone.png` under `$RSCHED_UI_SHOTS`, or nothing."""
    out = os.environ.get("RSCHED_UI_SHOTS")
    if not out:
        return
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    was = page.viewport_size or {"width": 1280, "height": 900}
    for label, width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 900})
        page.screenshot(path=str(folder / f"{name}-{label}.png"), full_page=True)
    page.set_viewport_size(was)
