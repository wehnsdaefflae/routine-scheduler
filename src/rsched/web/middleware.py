"""What wraps every HTTP response, and in what order. WebSocket scopes pass through untouched."""

from __future__ import annotations

from fastapi import FastAPI, Request
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .diagnostics import slow_requests
from .diagnostics.phases import PhaseInner, PhaseOuter

#: The Content-Security-Policy, narrow on purpose. A `blob:` document inherits the policy of the
#: page that made it, and the console shows every artifact from a blob: a `script-src` would stop
#: an HTML artifact's own scripts, which its sandboxed frame already contains, and a `style-src`
#: the inline styles the frontend sets. Nothing in the console uses `<object>` or `<embed>`, and
#: every frame it builds is its own origin's, so these two directives cost nothing.
POLICY = "object-src 'none'; frame-ancestors 'self'"

#: Below this a body is sent as it is: compressing a short reply costs more than it saves.
GZIP_MINIMUM_BYTES = 1024


class SecurityHeaders:
    """Set `POLICY` on every HTTP response, the refusals included."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_policy(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["content-security-policy"] = POLICY
            await send(message)

        await self.app(scope, receive, with_policy)


async def fresh_ui(request: Request, call_next):
    """Make the browser revalidate the console's files. Left to its own heuristics it caches the ES
    modules, and goes on rendering the old console after the daemon has updated itself.
    """
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith(("/static", "/docs")):
        response.headers["Cache-Control"] = "no-cache"
    return response


def install(app: FastAPI) -> None:
    """Wrap `app`, innermost first: each layer added goes OUTSIDE the ones before it.

    Gzip must stay inside the two function middlewares. Those re-emit every response as a stream,
    and gzip spares a small body only when it arrives whole: outside them it would compress every
    response and delete its Content-Length.

    The phase layers time what lies between them, so `PhaseOuter` is outside everything but the
    function middlewares: their own cost is in no phase. The timing middleware is outermost and
    measures them all.
    """
    app.add_middleware(PhaseInner)
    app.add_middleware(SecurityHeaders)
    app.add_middleware(GZipMiddleware, minimum_size=GZIP_MINIMUM_BYTES)
    app.add_middleware(PhaseOuter)
    app.middleware("http")(fresh_ui)
    slow_requests.install(app)
