"""The passes that open a relayed screen: a random token its frame carries in a cookie.

A cookie, because the frame's requests can carry nothing else the console chooses: noVNC builds its
own asset URLs, and neither they nor the socket's handshake take a header. Each screen has its own
passes, so one screen's never opens the other.
"""

from __future__ import annotations

import secrets
import time

from .screen import SCREENS, Screen

#: Long, because a screen is watched for hours, and a pass that expired midway would read as a
#: flaky screen rather than as an expired credential.
PASS_TTL_S = 12 * 3600


class ScreenPasses:
    """Every pass this process has minted and not yet purged (`app.state.screen_passes`)."""

    def __init__(self) -> None:
        self._expiries: dict[str, dict[str, float]] = {s.key: {} for s in SCREENS}

    def issue(self, screen: Screen) -> str:
        """Mint a pass for `screen`, purging its expired ones."""
        passes = self._expiries[screen.key]
        now = time.monotonic()
        for token, expiry in list(passes.items()):
            if expiry < now:
                passes.pop(token, None)
        token = secrets.token_urlsafe(32)
        passes[token] = now + PASS_TTL_S
        return token

    def admit(self, screen: Screen, token: str | None) -> bool:
        """True while `token` is an unexpired pass for THIS screen."""
        expiry = self._expiries[screen.key].get(token or "")
        return expiry is not None and expiry >= time.monotonic()
