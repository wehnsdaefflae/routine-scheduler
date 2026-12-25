"""The connection store: one `connections.json` beside `config.yaml`, keyed
`"<provider>:<account>"`, holding the OAuth tokens a routine run reads. The daemon/web process
is its SINGLE writer and writes atomically at mode 0600; a run only reads, through
`tokens_for_routine`. Token values are write-only through the API: `list_connections` returns
metadata, never tokens.
"""
from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rsched.core.paths import atomic_write_json, config_file, read_json

from .providers import access_token_var

CONNECTIONS_FILE = "connections.json"
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")   # provider id + account label shape
# One process writes, but two of its threads do (the connect callback and the refresh pass),
# so every read-modify-write holds this lock; other processes read whole files, written
# atomically.
_WRITE_LOCK = threading.Lock()


def connections_path() -> Path:
    return config_file().parent / CONNECTIONS_FILE


@dataclass
class Connection:
    """One connected account and its tokens, as `connections.json` holds it."""

    provider: str
    account: str
    access_token: str = ""
    refresh_token: str = ""
    expires_at: float = 0.0                    # unix seconds; 0 = non-expiring
    scopes: list[str] = field(default_factory=list)
    obtained_at: float = 0.0
    label: str = ""                            # provider-supplied display name
    needs_reauth: bool = False

    def key(self) -> str:
        return _conn_key(self.provider, self.account)

    def public(self) -> dict:
        """Metadata safe to return over the API — NEVER the tokens."""
        return {
            "provider": self.provider,
            "account": self.account,
            "label": self.label,
            "scopes": list(self.scopes),
            "expires_at": self.expires_at,
            "obtained_at": self.obtained_at,
            "needs_reauth": self.needs_reauth,
            "has_refresh": bool(self.refresh_token),
        }


_FIELDS = set(Connection.__dataclass_fields__)


def _conn_key(provider: str, account: str) -> str:
    return f"{provider}:{account}"


def load_connections() -> dict[str, Connection]:
    """All connections keyed `<provider>:<account>`; {} for a missing or corrupt file. A
    record's unknown keys are dropped and a malformed record is skipped.
    """
    raw = read_json(connections_path(), default={})
    out: dict[str, Connection] = {}
    if isinstance(raw, dict):
        for key, rec in raw.items():
            if not isinstance(rec, dict):
                continue
            try:
                out[key] = Connection(**{str(k): rec[k] for k in rec if k in _FIELDS})
            except TypeError:
                continue          # a record missing provider/account — drop it
    return out


def get_connection(provider: str, account: str) -> Connection | None:
    """One record, read fresh."""
    return load_connections().get(_conn_key(provider, account))


def list_connections() -> list[dict]:
    """Every connection's metadata, sorted by key — never a token value."""
    return [c.public() for c in sorted(load_connections().values(), key=lambda c: c.key())]


def is_label(account: str) -> bool:
    """Whether the store takes `account` as an account label — asked before a consent starts,
    so nobody signs in for a connection that cannot be kept.
    """
    return _KEY_RE.match(account) is not None


def set_connection(conn: Connection) -> None:
    if not (_KEY_RE.match(conn.provider) and is_label(conn.account)):
        raise ValueError(f"invalid provider/account: {conn.provider!r}/{conn.account!r}")
    with _WRITE_LOCK:
        conns = load_connections()
        conns[conn.key()] = conn
        _write(conns)


def update_connection(provider: str, account: str,
                      mutate: Callable[[Connection | None], Connection | None]) -> bool:
    """Load-mutate-write ONE record under the store lock — for a writer whose new value was
    computed OUTSIDE the lock, such as a token exchange that takes seconds: writing its
    snapshot back with `set_connection` could undo a re-authorization that landed meanwhile.
    `mutate` gets the current record (None when gone) and returns the one to write, or None
    to write nothing. Whether a record was written.
    """
    with _WRITE_LOCK:
        conns = load_connections()
        new = mutate(conns.get(_conn_key(provider, account)))
        if new is None:
            return False
        conns[new.key()] = new
        _write(conns)
        return True


def delete_connection(provider: str, account: str) -> bool:
    with _WRITE_LOCK:
        conns = load_connections()
        if _conn_key(provider, account) not in conns:
            return False
        del conns[_conn_key(provider, account)]
        _write(conns)
    return True


def tokens_for_routine(connections: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """`(env, warnings)` for a routine's `connections:` map ({provider: account}): the env
    vars its utils receive, `{"<PROVIDER>_ACCESS_TOKEN": access_token}`, and one warning per
    binding skipped because its connection is missing, empty or flagged `needs_reauth`.
    """
    env: dict[str, str] = {}
    warnings: list[str] = []
    store = load_connections()
    for provider, account in (connections or {}).items():
        conn = store.get(_conn_key(provider, str(account)))
        if conn is None:
            warnings.append(f"{provider}:{account} is not connected")
        elif conn.needs_reauth or not conn.access_token:
            warnings.append(f"{provider}:{account} needs re-authorization "
                            "(Settings → Connections → reconnect)")
        else:
            env[access_token_var(provider)] = conn.access_token
    return env, warnings


def _write(conns: dict[str, Connection]) -> None:
    path = connections_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {k: asdict(v) for k, v in conns.items()})
    try:
        path.chmod(0o600)
    except OSError:
        pass
