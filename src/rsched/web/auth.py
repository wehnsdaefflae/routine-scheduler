"""Who may make a request: the bearer dependency every guarded route carries, and its two tiers.

The PRIMARY token is the operator's and authorizes everything. The ROUTINE token, injected into util
subprocesses as `RSCHED_API_TOKEN`, may only read, and reads no wider than a run's sandbox: no run
rewrites any routine's config through the API. A new mutating route is therefore born sealed; a new
READ is open to runs until it is listed here.
"""

from __future__ import annotations

import secrets

from fastapi import HTTPException, Request
from starlette._utils import get_route_path

from .screens.screen import screen_for_path

#: The mutations a run may make, as (method, path prefix), each with its reason. None is needed.
ROUTINE_TOKEN_MUTATIONS: tuple[tuple[str, str], ...] = ()

#: The reads a run may NOT make: each hands a util what its jail or its grants withhold, and nothing
#: would log it as a crossing, because it is an authorized GET. A `*` stands for one segment.
#:
#: The cross-routine FILE reads (`/api/routines/{slug}/file`, `/api/runs/{id}/file`) are the same
#: class and deliberately absent: a routine may have been granted another's transcripts on purpose,
#: and shutting the door needs that grant expressed as an fs-read root first.
ROUTINE_TOKEN_DENIED_READS: tuple[str, ...] = (
    "/api/fs",                          # any directory listing on the host
    "/api/debug",                       # the daemon's own stacks
    "/api/settings",                    # every secret's name and the utils that declare it
    "/api/search",                      # every routine's transcripts, notes and ledgers
    "/api/machine",                     # the tokens that open each screen in the virtual machine
    "/api/routines/*/secrets",          # a routine's own secret names, and where its store lies
    "/api/conversations/*/secrets",
    "/browser-view",                    # the relayed screens: a keyboard and a mouse
    "/machine-view",
    "/api/hook-activity",               # what was said into every other routine's runs
    "/api/judge-evals",                 # transcript text of every routine
)

#: The tier refusal, which tells a run what to do instead.
_TIER_REFUSAL = (
    "the routine API token is read-only and reads no wider than the "
    "sandbox: config-mutating endpoints, the filesystem picker, the "
    "settings surface, a routine's secret names, cross-routine search, the "
    "daemon's stacks, the virtual machine and the relayed screens take the "
    "operator's primary token. A run that needs a "
    "config change proposes it via ask_user with config_patch; a file it may "
    "read is reached with read_file, and one outside its jail is an fs-read "
    "access request; a reminder is disposed of through the `remind` side "
    "field on any action (op=delete or revise for this routine's own rows, "
    "op=dead for a row in another store), never through a route here.")


def require_auth(request: Request) -> None:
    """Admit the request, or raise 401, or 403 for a routine token beyond its tier. An empty
    configured token disables auth.
    """
    server = request.app.state.server
    if not server.token:
        return
    header = request.headers.get("authorization", "").encode()
    path = _route_path(request)
    # constant-time on both tiers, over bytes: a non-ASCII `str` would raise
    if secrets.compare_digest(header, f"Bearer {server.token}".encode()):
        return
    if server.routine_token and secrets.compare_digest(
            header, f"Bearer {server.routine_token}".encode()):
        if _routine_token_allowed(request.method, path):
            return
        # `insufficient_scope` (RFC 6750 §3.1) tells static/data/api.js a TIER refusal from any
        # other 403: only then does it drop the stored token and ask for another.
        raise HTTPException(status_code=403, detail=_TIER_REFUSAL,
                            headers={"WWW-Authenticate": 'Bearer error="insufficient_scope"'})
    if _holds_screen_pass(request, path):
        return
    # A stream ticket is never accepted here: it opens a WebSocket (`live/streams.admits`), so one
    # that leaks with its URL cannot stand in for the bearer.
    raise HTTPException(status_code=401, detail="missing or invalid token")


def _holds_screen_pass(request: Request, path: str) -> bool:
    """Whether this GET is for a relayed screen whose pass cookie it carries. A cookie, because the
    frame's own asset requests can carry no header and no parameter the page chose.
    """
    screen = screen_for_path(path) if request.method == "GET" else None
    return screen is not None and request.app.state.screen_passes.admit(
        screen, request.cookies.get(screen.cookie))


def _route_path(request: Request) -> str:
    """The path the ROUTER dispatches this request on, the only one a tier may be judged by.

    Never `request.url.path`: that is re-parsed from the decoded path, so an encoded `?` or `#`
    inside a segment ends it early, and the path judged would not be the path served.
    """
    return get_route_path(request.scope)


def _routine_token_allowed(method: str, path: str) -> bool:
    if any(_in_subtree(path, prefix) for prefix in ROUTINE_TOKEN_DENIED_READS):
        return False
    return method in ("GET", "HEAD", "OPTIONS") or any(
        method == allowed and _in_subtree(path, prefix)
        for allowed, prefix in ROUTINE_TOKEN_MUTATIONS)


def _in_subtree(path: str, prefix: str) -> bool:
    """Whether `path` is `prefix` or lies under it, by whole segments: a bare `startswith` would
    catch a sibling route that merely shares the spelling. `*` matches any one segment.
    """
    want, have = prefix.split("/"), path.split("/")
    return len(have) >= len(want) and all(w in ("*", h) for w, h in zip(want, have,
                                                                         strict=False))
