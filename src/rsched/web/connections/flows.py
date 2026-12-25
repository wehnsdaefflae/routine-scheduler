"""The OAuth consents under way: what one remembers between its authorize URL and the provider's
callback, and the table that holds them.

The table is in memory, so a daemon restart loses the consents in flight, never a stored token.
Its callers are sync handlers on worker threads, so every access holds the lock, and a flow is
replaced rather than changed: a reader never sees one half-settled.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Literal

FLOW_TTL_S = 600

Status = Literal["pending", "connected", "error"]


@dataclass(frozen=True)
class PendingFlow:
    """One consent, with its own single-use secrets."""

    provider: str
    account: str
    redirect_uri: str
    #: What the card polls by.
    flow_id: str = field(default_factory=lambda: secrets.token_urlsafe(8))
    #: What the callback is recognized by. Unguessable, so it is also the CSRF guard.
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    #: The PKCE secret, sent only with the token exchange.
    code_verifier: str = field(default_factory=lambda: secrets.token_urlsafe(64))
    expires_at: float = field(default_factory=lambda: time.time() + FLOW_TTL_S)
    status: Status = "pending"
    error: str = ""

    @property
    def code_challenge(self) -> str:
        """The S256 challenge of `code_verifier`, which goes on the authorize URL."""
        digest = hashlib.sha256(self.code_verifier.encode()).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class PendingFlows:
    """The flows not yet expired, by id and by the `state` their callback carries."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._flows: dict[str, PendingFlow] = {}
        self._ids_by_state: dict[str, str] = {}

    def add(self, flow: PendingFlow) -> None:
        with self._lock:
            self._prune()
            self._flows[flow.flow_id] = flow
            self._ids_by_state[flow.state] = flow.flow_id

    def get(self, flow_id: str) -> PendingFlow | None:
        """The flow as it stands now, or None once unknown or expired."""
        with self._lock:
            self._prune()
            return self._flows.get(flow_id)

    def claim(self, state: str) -> PendingFlow | None:
        """The flow a callback's `state` names, or None. The state is consumed: a replayed
        redirect finds nothing, while the card can still poll the flow by its id.
        """
        with self._lock:
            self._prune()
            flow_id = self._ids_by_state.pop(state, None)
            return self._flows.get(flow_id) if flow_id else None

    def settle(self, flow: PendingFlow, status: Status, error: str = "") -> None:
        """Record how the consent ended, for the card's poll. A flow that expired meanwhile stays
        gone.
        """
        with self._lock:
            if flow.flow_id in self._flows:
                self._flows[flow.flow_id] = replace(flow, status=status, error=error)

    def _prune(self) -> None:
        """Drop the expired flows. The caller holds the lock."""
        now = time.time()
        for flow in [f for f in self._flows.values() if f.expires_at < now]:
            del self._flows[flow.flow_id]
            self._ids_by_state.pop(flow.state, None)
