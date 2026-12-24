"""`GET /api/credential-screen` — does this file carry a credential this instance stores?
Findings and coverage, never a value (D296, operator decision 2026-11-19, option a).

THE GAP IT CLOSES. D171 gave `rsched export` the NAMES of every stored credential
(`api_credential_names.py`) because the util's sandbox hides the stores themselves. Names
cannot be matched against file content — there is no value to compare — so the export has been
reporting `withheld_coverage: partial` and exiting 0 having compared NOTHING by value for the
central store and the OAuth connections. The daemon can compare, because it reads those stores
already; this route is that comparison, and `filescreen`'s module docstring holds the threat
model it was built against.

WHY A GET, AND WHY IT MATTERS. A screen reads; it writes nothing and prunes nothing — the
caller decides what to publish once it knows. So this is an ordinary read for the routine token
the export runs under, and `app.ROUTINE_TOKEN_MUTATIONS` stays empty (six tests and three docs
pin that tuple, and every entry in it is a hole in the "config is the user's" seal). The
daemon's job ends at the verdict; acting on it — withholding, pruning, refusing to push — is
the export's, where the policy already lives.

WHY IT IS A SIBLING OF `/api/settings`, NOT A CHILD. Same reason as the names route: the
routine token is refused that whole subtree (`app.ROUTINE_TOKEN_DENIED_READS`), and a screen
its only caller cannot reach is no screen at all.

THE DIGEST IS THE POINT OF THE CONTRACT. Each result carries the sha256 of the exact bytes
screened, so the caller can prove the file it publishes is the file that was screened — the
"bind a path plus checked bytes/digest to the operation" the decision asks for. A file that
changed under the read, or that the byte bound cut short, is reported as such and is never
`clean`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from rsched.redaction.filescreen import authorized_roots, screen_report

router = APIRouter(tags=["settings"])

#: Paths in one call. The stores are read once per call, so a batch is far cheaper than N
#: calls — but an unbounded list is a way to hold the daemon's thread for a very long time.
MAX_PATHS = 500

#: Query-string BYTES in one call, and the bound a caller must actually batch against.
#:
#: A path list rides the query string, so this call is bounded by something the route used to
#: know nothing about: the server refuses any request LINE over 65,536 bytes
#: (`h11_max_incomplete_event_size`) with an opaque `400 Invalid HTTP request received`, emitted
#: before authentication and therefore before this route exists. So `MAX_PATHS` alone was a
#: dishonest contract — a caller batching to it by COUNT produced a failure that reads like a
#: malformed request. Measured: 65,312 request-line characters are admitted and auth-checked,
#: 65,927 are refused, and real mirror paths average about 158 URL-encoded characters, so 500 of
#: them is roughly 79,000 and never arrives at all.
#:
#: This budget is deliberately UNDER that ceiling, leaving room for the method, the path, the
#: HTTP version and the headers that share the request line's allowance — so a list this route
#: accepts is a list the server will deliver, and a list over the budget gets THIS route's own
#: 400 naming the bytes rather than the server's opaque one. A caller batches on bytes, because
#: path lengths vary and a count cannot bound them.
#:
#: WHY 52 KiB AND NOT THE CALLER'S OWN 48 KiB. The one live caller (`rsched export`) already
#: splits its batches to fit 48 KiB, and a budget equal to its ceiling would leave a ONE-BYTE
#: margin: its measure adds a separator per path, so a worst-case batch computes 49,152 and sends
#: 49,151. A bound that a correct caller clears by one byte is not a contract — a client that
#: counts separators differently, or an encoder that escapes one more character, would be refused
#: for being right. So this sits above every published caller bound and 12 KiB below the server's
#: limit: enough that the two rules cannot collide from either side.
MAX_QUERY_BYTES = 52 * 1024


@router.get("/credential-screen")
def credential_screen(request: Request,
                      path: Annotated[list[str] | None, Query()] = None) -> dict:
    """Screen each `path` for stored credential values.

    Answers `screened` (one result per path: disposition, the NAMES of what it carries, the
    digest of the bytes read, whether it was truncated or changed underneath), `refused` (a
    path outside every authorized root, a symlink, a non-regular file), and `sources` (which
    credential sources the daemon could read, so a caller can tell an empty finding list over
    full coverage from one over partial).

    No response field can carry a credential value: the screen answers with names and counts
    only, and the names are what D171 already serves.

    BATCH ON BYTES, not on the path count. Two bounds hold, and the second is the operative one:
    at most `MAX_PATHS` paths, and at most `MAX_QUERY_BYTES` of query string — because the list
    rides the query string and the server refuses an over-long request line before this route is
    reached. `MAX_PATHS` long paths exceed the byte budget, so a caller that batches by count
    alone will eventually send a call that cannot arrive (F999).
    """
    if not path:
        raise HTTPException(status_code=400,
                            detail="name at least one absolute path to screen (?path=…)")
    if len(path) > MAX_PATHS:
        raise HTTPException(status_code=400,
                            detail=f"at most {MAX_PATHS} paths per call, asked {len(path)}")
    # The BYTES as the caller actually sent them, read off the raw query string rather than
    # re-encoded from the parsed list: the bound that matters is the one the SERVER measures,
    # and a re-encoding can differ from the wire (a plus for a space, an escape the caller did
    # not use). Over the budget, this 400 names the bytes — the failure a caller can act on,
    # unlike the server's own pre-authentication refusal of an over-long request line.
    sent = len(request.url.query.encode("utf-8"))
    if sent > MAX_QUERY_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"at most {MAX_QUERY_BYTES} query bytes per call, sent {sent} for "
                   f"{len(path)} path(s). This call rides the query string, which the server "
                   f"refuses whole over 64 KiB with an opaque 400 before this route is reached, "
                   f"so batch on BYTES rather than on a path count — path lengths vary, and "
                   f"{MAX_PATHS} long paths cannot be sent at all.")
    roots = authorized_roots(request.app.state.server)
    if not roots:
        raise HTTPException(status_code=503,
                            detail="this instance has no authorized root to screen inside")
    return screen_report(path, roots)
