"""The same-origin relay of every noVNC screen. Per `Screen`, from one implementation:

  GET  <prefix>/{path}       — the noVNC page and its assets
  WS   <prefix>/websockify   — the VNC stream
  POST /api<prefix>/pass     — mints the pass the other two are opened with

Relayed, because a page served over https may not open the insecure `ws://` socket an embedded
noVNC would dial. From the console's own origin the socket inherits its TLS and its auth.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

import httpx
import websockets
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

from .passes import PASS_TTL_S
from .screen import SCREENS, Screen, relay_headers

log = logging.getLogger("rsched.web.screen_view")

#: noVNC's files are small and local, so a slow upstream is a wedged one: fail fast.
ASSET_TIMEOUT_S = 15.0

#: The assets, mounted behind the console's auth dependency, which also admits a screen's pass.
router = APIRouter(tags=["screen-view"])

#: The sockets, which check the pass themselves: an HTTP dependency fails on a websocket scope. A
#: router of their own, so mounting them without the dependency cannot unauthenticate the assets.
ws_router = APIRouter(tags=["screen-view"])

#: The minting routes, under /api behind the bearer: handing out a pass is an operator's act.
pass_router = APIRouter(tags=["screen-view"])


def _unconfigured(screen: Screen) -> HTTPException:
    return HTTPException(503, f"no {screen.label} is configured — set {screen.config_field} "
                              "in Settings → server process")


def _grant(screen: Screen):
    async def grant_pass(request: Request) -> JSONResponse:
        """Mint the screen's pass, as a cookie scoped to its relay's path."""
        if not screen.configured(request.app.state.server):
            raise _unconfigured(screen)
        token = request.app.state.screen_passes.issue(screen)
        reply = JSONResponse({"ok": True, "ttl": PASS_TTL_S})
        # behind a TLS-terminating proxy the request itself reads `http`
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        reply.set_cookie(screen.cookie, token, max_age=PASS_TTL_S, path=screen.prefix,
                         httponly=True, samesite="strict",
                         secure=request.url.scheme == "https" or forwarded == "https")
        return reply
    return grant_pass


def _asset(screen: Screen):
    async def relay_asset(request: Request, path: str = "") -> Response:
        """Relay one noVNC asset. The caller's query is forwarded, so the console can ask the page
        for `view_only`, unless the configured URL carries its own.
        """
        try:
            url = screen.upstream_for(request.app.state.server, path)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if url is None:
            raise _unconfigured(screen)
        query = str(request.url.query or "")
        if query and "?" not in url:
            url = f"{url}?{query}"
        # A redirect is a hop the UPSTREAM chooses, and this process reaches networks its caller
        # does not: followed, it would make the relay an SSRF proxy. websockify sends none.
        try:
            async with httpx.AsyncClient(timeout=ASSET_TIMEOUT_S,
                                         follow_redirects=False) as client:
                up = await client.get(url, headers=screen.auth_headers())
        except httpx.HTTPError as exc:
            log.warning("%s-view: upstream %s unreachable: %s", screen.key, url, exc)
            raise HTTPException(502, f"the {screen.label} upstream did not answer: "
                                     f"{exc}") from exc
        if up.is_redirect:
            target = up.headers.get("location", "")
            log.warning("%s-view: upstream %s redirected to %s — refused", screen.key, url,
                        target)
            raise HTTPException(502, f"the {screen.label} upstream redirected this asset to "
                                     f"{target!r}; the relay does not follow redirects")
        return Response(content=up.content, status_code=up.status_code,
                        headers=relay_headers(up.headers),
                        media_type=up.headers.get("content-type"))
    return relay_asset


def _socket(screen: Screen):
    async def relay_socket(ws: WebSocket) -> None:
        """Relay the VNC stream, for a handshake carrying the same pass that admitted the page. An
        interactive one names its lease, which is held while the stream lasts; a preview names the
        screen's token and holds nothing.
        """
        lease = ws.query_params.get("lease", "") if screen.takes_token else ""
        if not lease:
            await _relay(ws, screen, ws.query_params.get("token", ""))
            return
        with ws.app.state.machine_viewers.watching(lease) as token:
            if token is None:
                await ws.close(code=1008, reason="this screen was closed — open it again")
                return
            await _relay(ws, screen, token)
    return relay_socket


async def _relay(ws: WebSocket, screen: Screen, token: str) -> None:
    """Admit the handshake, then carry its stream to the end."""
    server = ws.app.state.server
    try:
        upstream = screen.ws_upstream_for(server, token)
    except ValueError as exc:
        await ws.close(code=1008, reason=str(exc)[:120])
        return
    if upstream is None:
        await ws.close(code=1011, reason=f"no {screen.label} configured")
        return
    if server.token and not ws.app.state.screen_passes.admit(screen,
                                                             ws.cookies.get(screen.cookie)):
        await ws.close(code=1008, reason=f"missing or invalid {screen.key}-view pass")
        return
    await _bridge(ws, upstream, screen)


class _Dial(websockets.connect):
    """A connection to the configured upstream and to nowhere else: the library follows a
    redirect to any host by itself, and this process reaches networks its caller does not.
    """

    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


async def _bridge(ws: WebSocket, upstream: str, screen: Screen) -> None:
    """Carry binary frames both ways until either side ends, then end the other: a half-closed
    relay would hold the upstream socket open until a timeout.
    """
    # Only what was asked for: noVNC asks for no subprotocol, and a browser ends a handshake that is
    # answered with one.
    await ws.accept(subprotocol="binary" if "binary" in ws.scope["subprotocols"] else None)
    try:
        async with _Dial(
                upstream, subprotocols=[websockets.Subprotocol("binary")],
                additional_headers=screen.auth_headers(),
                max_size=None, open_timeout=10) as up:
            async def to_upstream() -> None:
                while True:
                    await up.send(await ws.receive_bytes())

            async def to_browser() -> None:
                async for message in up:
                    await ws.send_bytes(message.encode() if isinstance(message, str) else message)

            directions = [asyncio.create_task(to_upstream()), asyncio.create_task(to_browser())]
            await asyncio.wait(directions, return_when=asyncio.FIRST_COMPLETED)
            for task in directions:
                task.cancel()
                # Awaited even when done: asyncio logs an exception nobody retrieved as a fault,
                # and here one is how every closed page ends.
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
    except WebSocketDisconnect:
        pass                          # the ordinary end: the user navigated away
    except Exception as exc:          # a relay must REPORT a failure, never vanish quietly
        log.warning("%s-view: relay to %s ended: %s", screen.key, upstream, exc)
        with contextlib.suppress(RuntimeError):
            await ws.close(code=1011, reason="upstream relay failed")


for _screen in SCREENS:
    pass_router.add_api_route(_screen.pass_route, _grant(_screen), methods=["POST"],
                              name=f"{_screen.key}_view_pass")
    router.add_api_route(_screen.prefix + "/{path:path}", _asset(_screen), methods=["GET"],
                         name=f"{_screen.key}_view_asset")
    ws_router.add_api_websocket_route(_screen.prefix + "/websockify", _socket(_screen),
                                      name=f"{_screen.key}_view_socket")
