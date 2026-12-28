"""The instance's one virtual machine as the OPERATOR sees it: its state and who needs it, each
routine's screen in it, and the acts only the operator has. All of it is closed to a run's token,
because the state carries the keys to every screen (`auth.ROUTINE_TOKEN_DENIED_READS`).
"""

from __future__ import annotations

from .routes import router

__all__ = ["router"]
