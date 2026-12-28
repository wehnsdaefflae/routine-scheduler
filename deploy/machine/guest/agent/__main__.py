"""The agent's door: HTTP over a Unix socket only its own user can open (SCREEN.md).

The socket's owner and mode are the whole authorisation, and a web page in the session's browser
cannot reach a Unix socket. Single-threaded on purpose: AT-SPI is a D-Bus client that does not want
two walks interleaved, and the util is one caller taking one turn at a time.
"""
from __future__ import annotations

import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import UnixStreamServer

from . import xctl
from .desktop import ACTING, Desktop, RefusedError

#: The largest request body: the largest file in base64, with room for its JSON.
BODY_MAX = 40 * 1024 * 1024
#: How long an action gets to redraw the screen before the screenshot after it.
SETTLE_S = 0.4
#: How long the session's window manager may take to start. Well below what the supervisor waits for
#: the door (`screens.START_WAIT_S`): a session without one can still be looked at.
MANAGER_WAIT_S = 20.0


class Handler(BaseHTTPRequestHandler):
    """POST /<operation> with a JSON body runs `Desktop.op_<operation>`; every reply is JSON."""

    desktop = Desktop()
    server_version = "desktop-agent/2"

    def address_string(self) -> str:
        return "local"              # a Unix peer has no address

    def _reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        op = self.path.strip("/").replace("-", "_")
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > BODY_MAX:
                raise RefusedError("request body too large")
            req = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(req, dict):
                raise RefusedError("the body must be a JSON object")
            method = getattr(self.desktop, f"op_{op}", None)
            if method is None:
                raise RefusedError(f"no such operation: /{op}")
            result = method(req)
            if op in ACTING and req.get("shot", True):
                time.sleep(float(req.get("settle", SETTLE_S)))
                result["after"] = self.desktop.op_shot({"scale": req.get("scale")})
                active = xctl.active_window()
                result["active"] = active and active["title"]
            self._reply(200, result)
        except (RefusedError, xctl.InputError, ValueError, KeyError) as exc:
            self._reply(400, {"error": str(exc)})
        except OSError as exc:              # a file op the guest refused: read-only, no space…
            self._reply(400, {"error": f"{exc.strerror or exc}: {exc.filename or ''}".strip()})
        except Exception as exc:
            self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_GET(self) -> None:
        self._reply(405, {"error": "every operation is a POST with a JSON body"})


def make_server(path: Path) -> UnixStreamServer:
    """The door at `path`, which nobody but this user may open from the moment it is there."""
    path.unlink(missing_ok=True)
    before = os.umask(0o177)
    try:
        return UnixStreamServer(str(path), Handler)
    finally:
        os.umask(before)


def main() -> int:
    # Not for the programs it launches: they are Debian's and bring their own modules.
    os.environ.pop("PYTHONPATH", None)
    path = Path(os.environ["DESKTOP_AGENT_SOCKET"])
    # The screen counts as open once this door is, so it opens on a desktop that can be used.
    if not xctl.wait_until_managed(MANAGER_WAIT_S):
        sys.stderr.write(f"[desktop-agent] no window manager after {MANAGER_WAIT_S:g} s\n")
    server = make_server(path)
    sys.stderr.write(f"[desktop-agent] listening on {path}\n")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
