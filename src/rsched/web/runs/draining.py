"""The ONE refusal a route gives while the daemon drains for a restart, and the ONE wording it
gives it in.

A route that has to WAKE a run asks this before it writes anything: the wake would be refused
and nothing re-drives an inbox after the restart, so whatever was written would be stranded and
the retry would double it. Written twice, the two copies drift — one reading `draining` through
a default admits the message it was meant to refuse — so every caller asks here.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

#: What every refusal of a message says of the message itself, whatever refused it. It says NOT
#: saved, because a resend after a "maybe" is how one message becomes two.
UNSAVED = "your message was NOT saved"

#: What a person is told when the message could not be filed because of the restart.
NOT_SAVED = (f"the server is restarting — {UNSAVED}. Resend it once, in a "
             "moment, after the server is back (repeated resends only pile up duplicates).")


def refuse_while_draining(request: Request, detail: str) -> None:
    """503 while the daemon drains for a restart; nothing happens when it is not draining.

    `draining` is read off the runner directly: a runner without it is a broken wiring, and
    raising here is how that is seen, rather than admitting every message in a restart.
    """
    if request.app.state.runner.draining:
        raise HTTPException(503, detail)
