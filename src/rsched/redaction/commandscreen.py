"""Screening COMMAND TEXT for the credential values this instance stores, on the way INTO a
record. The capture seam screens what a command prints with the secrets it was handed; a
`shell` command is handed none, so the set here is the instance's own needle set, read once
per process (a credential stored mid-run is a needle from the next run on). Only the recorded
copy is screened, never the text that executes, and only a value the instance STORES is
matched: a credential it does not hold stays verbatim. The needles are collected without the
routine homes, so a routine's webhook token is not among them.
"""

from __future__ import annotations

import logging

from . import needles

log = logging.getLogger("rsched.commandscreen")

#: The action fields that carry COMMAND TEXT: the `shell` command line, and the argument vector
#: of a `util` or `script` call — a credential passed inline reads the same in either.
COMMAND_FIELDS = ("command",)
ARGV_FIELDS = ("args",)

#: The process-wide needle set, in a holder so that no `global` statement rebinds a name.
_CACHE: dict[str, needles.Needles] = {}


def _stored() -> needles.Needles:
    """The instance's needle set, collected once per process. A collection that raises is
    logged and cached as an EMPTY set, so screening then does nothing rather than cost the run
    its turn — which is why an empty set must never be read as a clean one.
    """
    if "needles" not in _CACHE:
        try:
            _CACHE["needles"] = needles.collect()
        except Exception as exc:
            log.warning("command screening collected no needles: %s: %s",
                        type(exc).__name__, exc)
            _CACHE["needles"] = needles.Needles()
    return _CACHE["needles"]


def reset() -> None:
    """Drop the cached needle set — the next screen collects it again."""
    _CACHE.clear()


def screened(text: str) -> str:
    """`text` with every stored credential value replaced by its `[secret NAME redacted]`."""
    return _stored().redact(text) if text else text


def screened_capped(text: str, cap: int = 200) -> str:
    """`text` screened, then cut to `cap` — the bounded one-line specimen a durable record
    keeps of an action. The screen runs BEFORE the cap, so a marker is never cut in half.
    """
    return screened(text)[:cap]


#: How much of a long action's END a record may keep beside the capped head. A refusal's
#: evidence is routinely at the end — what an `ask_user` card is missing lives AFTER its
#: options — so a record holding only the head cannot show what was refused.
TAIL_CAP = 400


def screened_tail(text: str, cap: int = 200, tail: int = TAIL_CAP) -> str:
    """The END of `text`, screened — what `screened_capped` cut off, bounded to `tail`.

    "" when nothing was cut, so a short action carries no second field at all rather than a
    duplicate of the first. The head stays exactly what it was: it is a MATCH TARGET (a
    reminder regex, a rule trigger) and widening it would change what every stored specimen
    offers a future pattern. This is a separate, read-only field for the auditor.
    """
    whole = screened(text)
    return whole[cap:][-tail:] if len(whole) > cap else ""


def screened_action(action: dict) -> dict:
    """A COPY of `action` whose command text is screened — what a record stores. The copy is
    shallow and only the screened fields are rebuilt, so an action carrying no command text
    is recorded unchanged.
    """
    out = dict(action)
    for name in COMMAND_FIELDS:
        value = out.get(name)
        if isinstance(value, str) and value:
            out[name] = screened(value)
    for name in ARGV_FIELDS:
        value = out.get(name)
        if isinstance(value, list) and value:
            out[name] = [screened(a) if isinstance(a, str) else a for a in value]
    return out
