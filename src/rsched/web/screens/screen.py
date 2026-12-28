"""The relayed noVNC screens: where each is mounted, what configures it, and the upstream addresses
its relay may dial.

Everything a caller chooses about the upstream hop is proved here. Scheme and host come from the
operator's configured URL alone, an asset path that could climb out is refused, and the token that
picks one of the machine's screens must have the broker's shape.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit

from rsched.config import ServerConfig
from rsched.sandbox.machine.client import control_dir
from rsched.secrets import store as secret_store

log = logging.getLogger("rsched.web.screen_view")

#: Headers that describe one hop's connection or encoding rather than the message (RFC 9110
#: §7.6.1). Forwarded, they garble the response the relay sends on.
DROP_HEADERS = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade", "content-encoding",
    "content-length", "host",
})

#: A screen's token as the machine's broker makes it. Proved before it goes into an upstream URL, so
#: the browser chooses WHICH screen and nothing else about the hop.
SCREEN_TOKEN = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True)
class Screen:
    """One relayed screen. Every rule that makes a relay safe is a method here or a route built
    from the row, so no screen can miss one.
    """

    key: str            # "browser" / "machine": whose passes, and the log's word
    prefix: str         # the mount point; static/components/screens/relay.js spells it too
    config_field: str   # the ServerConfig field naming the upstream noVNC page
    bearer: Callable[[], str]   # reads what the upstream's door checks; OSError: unreadable
    cookie: str         # the pass cookie's name
    label: str          # the noun of every refusal
    takes_token: bool = False   # one upstream serves many screens: ?token= picks one to look at,
                                # and ?lease= one held open, whose token the lease knows

    def configured(self, server: ServerConfig) -> str:
        """The configured noVNC page address, "" when this screen is not published."""
        return (getattr(server, self.config_field, "") or "").strip()

    def owns(self, path: str) -> bool:
        """True for the mount point and anything under it, judged by whole segments."""
        return path == self.prefix or path.startswith(self.prefix + "/")

    @property
    def pass_route(self) -> str:
        """Where the pass is minted, under /api."""
        return self.prefix + "/pass"

    def upstream_for(self, server: ServerConfig, path: str) -> str | None:
        """The upstream URL of an asset, or None when nothing is configured. `path` is the part
        after the mount point; "" is the configured page itself, query included. Raises
        ValueError for a path that would climb out of the upstream's tree.
        """
        configured = self.configured(server)
        base = _base(configured, self.config_field)
        if base is None:
            return None
        scheme, netloc, dirpath = base
        suffix = _safe_suffix(path)
        if not suffix:
            page = urlsplit(configured)
            return urlunsplit((page.scheme, page.netloc, page.path or "/", page.query, ""))
        return urlunsplit((scheme, netloc, dirpath + suffix, "", ""))

    def ws_upstream_for(self, server: ServerConfig, token: str = "") -> str | None:
        """The upstream websockify URL, or None when nothing is configured. A screen that
        `takes_token` raises ValueError for one of the wrong shape; any other forwards no query.

        A plain `ws://` upstream is expected: the console terminates the browser's TLS, and the
        hop behind it is loopback or a private network.
        """
        base = _base(self.configured(server), self.config_field)
        if base is None:
            return None
        scheme, netloc, dirpath = base
        query = ""
        if self.takes_token:
            if not SCREEN_TOKEN.fullmatch(token or ""):
                raise ValueError(f"the {self.label} socket needs ?token=<32 hex> — the token "
                                 "/api/machine reports for the screen to open")
            query = urlencode({"token": token})
        ws_scheme = "wss" if scheme == "https" else "ws"
        return urlunsplit((ws_scheme, netloc, dirpath + "websockify", query, ""))

    def auth_headers(self) -> dict[str, str]:
        """The bearer the upstream's door requires, since VNC authenticates nothing itself. Empty
        when there is none to read: the door's own 401 then names what is missing.
        """
        try:
            token = self.bearer().strip()
        except OSError:
            return {}
        return {"Authorization": f"Bearer {token}"} if token else {}


def _stored(name: str) -> str:
    """A bearer of the central secrets store, "" when it holds none."""
    return secret_store.load_secrets().get(name) or ""


def _broker_key() -> str:
    """The key the machine's broker makes at its first start. The operator never handles it, and no
    run can read it.
    """
    return (control_dir() / "key").read_text(encoding="ascii")


BROWSER = Screen(key="browser", prefix="/browser-view", config_field="browser_view_url",
                 bearer=partial(_stored, "BROWSER_CDP_TOKEN"), cookie="rsched_browser_view",
                 label="browser screen")
#: The screens in the one virtual machine, all behind one noVNC page.
MACHINE = Screen(key="machine", prefix="/machine-view", config_field="machine_view_url",
                 bearer=_broker_key, cookie="rsched_machine_view",
                 label="screen in the machine", takes_token=True)
SCREENS: tuple[Screen, ...] = (BROWSER, MACHINE)


def screen_for_path(path: str) -> Screen | None:
    """The relayed screen a request path belongs to, if any."""
    return next((s for s in SCREENS if s.owns(path)), None)


def relay_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """The upstream headers worth returning to the browser."""
    return {k: v for k, v in headers.items() if k.lower() not in DROP_HEADERS}


def _base(configured: str, field: str) -> tuple[str, str, str] | None:
    """(scheme, netloc, directory) of the configured noVNC page, or None if unset. The value names
    the PAGE, and the assets are its siblings; a bare origin's directory is the root.
    """
    if not configured:
        return None
    parts = urlsplit(configured)
    if not parts.scheme or not parts.netloc:
        log.warning("%s %r has no scheme/host — ignoring it", field, configured)
        return None
    path = parts.path or "/"
    dirpath = path if path.endswith("/") else path.rsplit("/", 1)[0] + "/"
    return parts.scheme, parts.netloc, dirpath


def _safe_suffix(path: str) -> str:
    """The relative path as given, or ValueError if it could escape the upstream's mount.

    Judged fully DECODED, because the relay forwards what the router left encoded and the upstream
    decodes the rest. Any `..` at all is refused, no noVNC asset having one in its name, so how the
    separator is spelled does not matter.
    """
    p = (path or "").strip()
    if p.startswith("/"):
        raise ValueError(f"absolute path is not relayable: {path!r}")
    decoded = p
    while (step := unquote(decoded)) != decoded:     # each pass shortens it: terminates
        decoded = step
    if ".." in decoded:
        raise ValueError(f"path escapes the upstream: {path!r}")
    return p
