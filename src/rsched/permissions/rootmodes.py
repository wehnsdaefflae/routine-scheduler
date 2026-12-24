"""The ROOT COMMAND CHECK's three modes, and the warning options that switch between them.

A run holding a machine that logs in with root rights has its calls rated before they run.
The routine's `root_check` says which: `remote` (the default) the `remote` util's calls to
such a machine, `any` every tool call the run makes, `off` none. A warning offers approve,
decline and, for each OTHER mode, a switch to it for this run or from now on. The engine and
the web both read a clicked option through `parse`, so the words a person clicks and the
change that lands cannot drift apart.
"""

from __future__ import annotations

from typing import Literal

RootCheck = Literal["remote", "any", "off"]
MODES: tuple[RootCheck, ...] = ("remote", "any", "off")
DEFAULT: RootCheck = "remote"
#: What each mode checks, as the warning and the settings say it.
LABELS: dict[str, str] = {"remote": "remote commands only", "any": "every tool call",
                          "off": "nothing (check off)"}
#: How long a switch lasts: the engine applies `run`, the web writes `general` to routine.yaml.
SCOPES = {"run": "for this run", "general": "from now on"}
APPROVE, DECLINE = "approve", "decline"
#: The decision type a warning is filed under; it settles like an approval.
QTYPE = "command-approval"


def option(mode: str, scope: str) -> str:
    """The option text that approves the call and switches the check to `mode` for `scope`."""
    return f"approve, then check {LABELS[mode]} {SCOPES[scope]}"


def options(current: str) -> list[str]:
    """What a warning raised under `current` offers: the decision, then each switch."""
    return [APPROVE, DECLINE, *(option(m, s) for m in MODES if m != current for s in SCOPES)]


def parse(text: str) -> tuple[str, str] | None:
    """`(mode, scope)` when `text` is one of the switch options, else None."""
    wanted = text.strip().lower()
    return next(((m, s) for m in MODES for s in SCOPES if option(m, s) == wanted), None)
