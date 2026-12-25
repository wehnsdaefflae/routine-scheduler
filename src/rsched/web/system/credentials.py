"""What a redactor outside the daemon may ask about the stored credentials: their NAMES, and
whether a named file carries one of their values. No response ever holds a value.

The sandbox hides every credential store from utils and shells, so the off-box export cannot
read what it has to scrub; the daemon can, and answers these two questions for it. Both are GETs
and siblings of `/api/settings` rather than children: the export runs under the routine token,
which makes no mutation and is refused that subtree. Acting on a verdict stays the caller's.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from rsched.connections.store import Connection
from rsched.redaction.filescreen import authorized_roots, screen_report
from rsched.secrets import store as secret_store

router = APIRouter(tags=["settings"])

#: The config keys whose value is a credential: the two bearer tiers (`first_boot.TOKEN_KEYS`)
#: and an endpoint's inline keys. Served so a redactor need not hardcode them.
CONFIG_CREDENTIAL_FIELDS = ("token", "routine_token", "api_key", "password", "secret")

#: What marks a `Connection` field as holding a credential.
CREDENTIAL_HINTS = ("token", "secret", "password", "key")

#: Paths in one screen call. A batch reads the stores once, but an unbounded one would hold the
#: daemon's thread for as long as the caller liked.
MAX_PATHS = 500

#: Query-string bytes in one screen call — the bound a caller must batch against, since path
#: lengths vary. The server refuses a request line over 64 KiB with an opaque 400 before any
#: route runs. This sits far enough below that to leave room for the rest of the request, and
#: above the 48 KiB the export batches to, so a caller at its own limit is never refused here.
MAX_QUERY_BYTES = 52 * 1024


def _connection_credential_fields() -> list[str]:
    """The `Connection` fields that hold a credential, read off the dataclass so that a new token
    field is redacted from the day it exists.
    """
    return sorted(f.name for f in fields(Connection)
                  if any(hint in f.name for hint in CREDENTIAL_HINTS))


def _scoped_names() -> list[str]:
    """The union of every routine's own secret names, unattributed: whose a name is stays inside
    the daemon, because a scoped secret is invisible to every other routine.
    """
    scoped_dir = secret_store.secrets_path().parent / secret_store.SCOPED_DIR
    names: set[str] = set()
    if scoped_dir.is_dir():
        for store in sorted(scoped_dir.glob("*.env")):
            names.update(secret_store.routine_secret_keys(store.stem))
    return sorted(names)


@router.get("/credential-names")
def credential_names() -> dict:
    """Names only: `central` is the shared store's (already in every run's prompt), `scoped` the
    routines' own as one unattributed union, `connection_fields` and `config_fields` the field
    names that hold a credential in the OAuth store and the config file.
    """
    return {
        "central": secret_store.secret_keys(),
        "scoped": _scoped_names(),
        "connection_fields": _connection_credential_fields(),
        "config_fields": sorted(CONFIG_CREDENTIAL_FIELDS),
    }


@router.get("/credential-screen")
def credential_screen(request: Request,
                      path: Annotated[list[str] | None, Query()] = None) -> dict:
    """Screen each `path` for stored credential values.

    Answers `screened` (per path: disposition, the NAMES of what it carries, the sha256 of the
    bytes read, whether it was truncated or changed underneath), `refused` (a path outside every
    authorized root, a symlink, a non-regular file) and `sources` (which credential sources the
    daemon could read, so an empty finding list over partial coverage is not taken for a clean
    one). The digest lets a caller prove that the file it publishes is the file that was screened.

    Batch on BYTES (`MAX_QUERY_BYTES`), not on the path count: `MAX_PATHS` long paths do not fit
    one request line.
    """
    if not path:
        raise HTTPException(status_code=400,
                            detail="name at least one absolute path to screen (?path=…)")
    if len(path) > MAX_PATHS:
        raise HTTPException(status_code=400,
                            detail=f"at most {MAX_PATHS} paths per call, asked {len(path)}")
    # the raw query string, not the parsed list re-encoded: the server's limit is on the bytes
    # the caller sent, and a re-encoding can differ from them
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
