"""Why a command must not run: what composing its jail, or its way into the machine, raises."""

from __future__ import annotations


class SandboxRefusal(Exception):  # noqa: N818 — a refusal decision, not an error condition
    """The jail cannot be composed as specified and the call must not run — the caller turns
    this into the call's error observation.
    """


class JailUnavailableError(SandboxRefusal):
    """`sandbox: strict` on a kernel that cannot enforce the jail the call needs."""
