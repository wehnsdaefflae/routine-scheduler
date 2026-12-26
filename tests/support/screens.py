"""The relayed screens in the console: an upstream that is not there, one that answers, and the
sockets a page opens to either."""

from __future__ import annotations

import re

#: An address with NOTHING behind it: port 1 refuses at once, so a dock settles on "screen
#: unreachable" without waiting out a timeout. Never a port a deployment may publish a real screen on.
DEAD_SCREEN = "http://127.0.0.1:1/vnc.html"

#: A live screen speaks first, and this is all a dock waits for before it mounts a frame.
RFB_BANNER = b"RFB 003.008\n"

#: Either side of the width from which a dock rests open.
DOCK_OPEN = {"width": 1960, "height": 950}
DOCK_FOLDED = {"width": 1440, "height": 900}

BROWSER = "browser-view"
DESKTOP = "desktop-view"


def dials(page, prefix: str) -> list[str]:
    """Every socket the page opens to the relay `prefix` from now on; the list keeps filling. A
    dock's first probe IS its connection attempt."""
    sockets: list[str] = []
    page.on("websocket",
            lambda ws: sockets.append(ws.url) if f"/{prefix}/websockify" in ws.url else None)
    return sockets


def answering(page, prefix: str) -> None:
    """Put a live screen behind the relay `prefix`."""
    page.route_web_socket(re.compile(rf"/{prefix}/websockify"), lambda ws: ws.send(RFB_BANNER))


def go_to(page, route: str) -> None:
    """Navigate as a link does, without a new page load: a dock lives outside the page it is on."""
    page.evaluate("(hash) => { location.hash = hash; }", route)
