"""The CLOSING asks a finishing run leaves behind, selected for its finish to show.

A `closing` ask (`messages/askclass.py`) is made after the job is done and nothing waits on it, so
its natural reader is whoever reads what the run DID. This only SELECTS: it files, answers and
expires nothing, and never changes what the run does. Shown are this run's own asks, still open
and not yet answered.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rsched.messages import askclass
from rsched.messages.questions import open_questions

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

#: What a surface needs about one closing ask; the answer route handles the rest from the qid.
FIELDS = ("qid", "question", "options", "default")


def of_record(record: dict) -> str:
    """The CLASS this record means. One that names none reads as `closing`: shown beside the
    summary rather than hidden.
    """
    return askclass.BLOCKING if record.get("class") == askclass.BLOCKING else askclass.CLOSING


def for_run(ctx: RunContext) -> list[dict]:
    """This run's own open CLOSING asks, oldest first. A store that cannot be read yields
    nothing: a finish must never fail over something that only adds to what there is to read.
    """
    try:
        records = open_questions(ctx.routine.dir)
    except OSError:
        return []
    own = f"q-{ctx.run_ts}-"     # every qid this run minted (core.ids.question_id)
    return [{key: record[key] for key in FIELDS if record.get(key)}
            for record in records
            if str(record.get("qid") or "").startswith(own)
            and not record.get("answered")
            and of_record(record) == askclass.CLOSING]
