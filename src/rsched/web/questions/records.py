"""What every decision route shares: the record behind a qid, and the event that one changed.

An AUDIT decision has no record here: it lives in the self-audit report, so it can be answered
and nothing else.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException, Request

from rsched.config import ServerConfig
from rsched.messages import withdraw
from rsched.readmodels.decisions.catalog import find_question, record_dir


def standing_record(server: ServerConfig, qid: str) -> dict:
    """The row for `qid` unless its card was withdrawn: 404 for no record, 409 for a withdrawn
    one, whose archive row is the only account of the withdrawal and whose answer no run would
    read. A question a run has already consumed the answer to still stands — a second answer is
    the operator's latest word.
    """
    match = find_question(server, qid)
    if match is None:
        raise HTTPException(404, f"no open question {qid!r}")
    if withdraw.withdrawn(match):
        raise HTTPException(409, f"{qid} was withdrawn — there is no open question left to act on")
    return match


def answered_dir(server: ServerConfig, qid: str) -> tuple[str, Path]:
    """(asker's slug, its directory) for a decision still in the catalog or settled so long ago
    that only its archive row is left; 404 when neither exists.
    """
    match = find_question(server, qid)
    if match is not None:
        return str(match["routine"]), record_dir(server, match)
    for home in (server.routines_home, server.conversations_home, server.background_home):
        for archive in sorted(home.glob("*/questions/answered")):
            if (archive / f"{qid}.json").is_file():
                asker = archive.parent.parent
                return asker.name, asker
    raise HTTPException(404, f"no answer on record for {qid!r}")


def announce(request: Request, qid: str, routine: str) -> None:
    """Tell every open view that `qid` changed, so it resyncs at once. Safe from a worker
    thread: the bus marshals onto the loop itself.
    """
    request.app.state.bus.publish({"event": "question_answered", "qid": qid, "routine": routine})
