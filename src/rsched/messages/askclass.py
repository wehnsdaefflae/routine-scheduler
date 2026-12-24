"""What CLASS of question a decision record is — blocking or closing.

The class answers "could the run do the work it was fired to do without this answer?", which is
ORTHOGONAL to `mode` ("did this run's process sit and wait for it?"). It lets every surface sort
the operator's queue by what is actually holding work up. The SUBJECT sets the default — a typed
access request is blocking, a plain question closing — and the run may raise a question to
blocking with `blocks_work`, never lower one: it cannot talk itself out of its own blocker.
"""

from __future__ import annotations

#: The run could not do the work it was fired to do without this answer.
BLOCKING = "blocking"
#: The run finished its work without it; the answer shapes the NEXT run.
CLOSING = "closing"

CLASSES = (BLOCKING, CLOSING)


def of(*, request: list[str] | None = None, blocks_work: object = False) -> str:
    """The class a decision record carries. `request` is the record's access-request ids and
    `blocks_work` the asking action's own override, taken for its truthiness.
    """
    return BLOCKING if (request or blocks_work) else CLOSING
