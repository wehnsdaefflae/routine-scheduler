"""The ADMIN conversation leg — a one-leg lift of capability gating, unlocked only by a web
request that carried a valid `RSCHED_ADMIN_TOKEN`.

The web layer validates the token and drops a one-shot marker in the run dir; the engine reads
it once at init, builds that leg's `GrantPolicy` with `admin=True` and clears it. The token
never reaches the engine, and the marker is never persisted to routine.yaml or inherited by a
child run. Admin lifts CAPABILITY gating only (gated kinds, reserved utils, run-history depth):
the structural and ownership gates stay, and every action taken under it is logged.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, atomic_write_json, read_json

ADMIN_MARKER = "admin.json"
ADMIN_TOKEN_ENV = "RSCHED_ADMIN_TOKEN"  # noqa: S105 — an env-var NAME, not a secret value
ADMIN_AUDIT_FILE = "admin-audit.jsonl"
#: The request header that asks for an admin leg — a factor ADDED to the bearer, never a
#: substitute for it.
ADMIN_HEADER = "x-admin-token"


def admin_token_valid(presented: str | None) -> bool:
    """True when `presented` matches the configured admin token, compared in constant time.
    Fail-closed: an unset or empty token disables admin for the whole instance, and a dummy
    compare still runs so the branch is no timing oracle for the token's presence.
    """
    configured = os.environ.get(ADMIN_TOKEN_ENV) or ""
    presented = presented or ""
    if not configured:
        secrets.compare_digest("x" * 32, presented or "y")
        return False
    return secrets.compare_digest(configured, presented)


def write_admin_marker(run_dir: Path) -> None:
    """Drop the one-shot marker for the next leg — only ever after `admin_token_valid`."""
    atomic_write_json(Path(run_dir) / ADMIN_MARKER, {"admin": True, "ts": now_iso()})


def admin_marker(run_dir: Path) -> bool:
    """True if this leg was unlocked as an admin conversation."""
    obj = read_json(Path(run_dir) / ADMIN_MARKER)
    return bool(obj.get("admin")) if isinstance(obj, dict) else False


def clear_admin_marker(run_dir: Path) -> None:
    """One-shot: admin covers exactly the leg the operator authenticated, nothing after."""
    try:
        (Path(run_dir) / ADMIN_MARKER).unlink(missing_ok=True)
    except OSError:
        pass


def log_admin_action(routines_home: Path, *, run_id: str, kind: str, brief: str = "") -> None:
    """Append one line per action taken under admin to `.control/admin-audit.jsonl`, so the
    bypass is never silent. Best-effort: an I/O error never blocks the run.
    """
    try:
        append_jsonl(Path(routines_home) / ".control" / ADMIN_AUDIT_FILE,
                     {"ts": now_iso(), "run_id": run_id, "kind": kind, "brief": brief[:200]})
    except OSError:
        pass
