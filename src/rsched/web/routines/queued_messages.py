"""Rewriting and withdrawing a message that still waits in an inbox — shared by the routine's
Messages page, a conversation's own queue and the audit feedback editor.

One resolver (`queued_message`) decides which file an id may address, so its guard holds on every
endpoint. A message a run has already consumed is a 404, never re-created.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel

from rsched.core.ids import now_iso
from rsched.core.paths import read_json
from rsched.messages import inbox as inbox_mod

#: The only inbox filenames a web write may address. It keeps out `answer-*` files, which belong
#: to the Decisions page, and any path segment.
_MSG_ID_RE = re.compile(r"^msg-[\w.+-]+$")

#: The structured fields of the audit editor's feedback. They describe the text it composed, so a
#: free-text rewrite drops them; every other key (`report`, `from`, `attachments`) is kept.
_FEEDBACK_FIELDS = ("kind", "target", "choice", "raw")


class MessageBody(BaseModel):
    text: str = ""


def _gone(noun: str) -> HTTPException:
    return HTTPException(404, f"this {noun} is no longer queued — a run already consumed it")


def queued_message(inbox: Path, msg_id: str, *, via: str = "",
                   noun: str = "message") -> tuple[Path, dict]:
    """The still-queued file an id names and its record, or 404.

    `via` narrows resolution to the messages one channel wrote. The default is no filter, so a
    channel's own editor must state it or it reaches every queued file. `noun` names the thing in
    both 404s.
    """
    if not _MSG_ID_RE.fullmatch(msg_id):
        raise HTTPException(404, f"malformed {noun} id {msg_id!r}")
    path = inbox / f"{msg_id}.json"
    obj = read_json(path)
    if not (isinstance(obj, dict) and (not via or obj.get("via") == via)):
        raise _gone(noun)
    return path, obj


def rewrite_queued_message(inbox: Path, msg_id: str, edit: Callable[[dict], dict], *,
                           via: str = "", noun: str = "message") -> dict:
    """Rewrite a queued record in place through `inbox.rewrite_message` — never a plain write to
    the resolved path, which would re-create a message consumed since and deliver it twice.
    """
    path, _ = queued_message(inbox, msg_id, via=via, noun=noun)
    try:
        return inbox_mod.rewrite_message(path, edit)
    except LookupError:
        raise _gone(noun) from None


def clean_text(text: str) -> str:
    """Message text as it is stored: newlines normalized (multipart sends CRLF) and trimmed."""
    return text.replace("\r\n", "\n").strip()


def required_text(text: str) -> str:
    """`clean_text`, or the 400 for a message that says nothing."""
    if not (cleaned := clean_text(text)):
        raise HTTPException(400, "empty message")
    return cleaned


def rewrite_queued(inbox: Path, msg_id: str, body: MessageBody, *, via: str = "") -> dict:
    """Replace a queued message's text and return the record. The file and its `ts` stay, so its
    place in the queue holds; `edited` is stamped so a run can tell.
    """
    text = required_text(body.text)
    return rewrite_queued_message(inbox, msg_id, lambda prev: {
        **{k: v for k, v in prev.items() if k not in _FEEDBACK_FIELDS},
        "text": text, "edited": now_iso()}, via=via)


def withdraw_queued(inbox: Path, msg_id: str, *, via: str = "") -> None:
    """Withdraw a queued message: no run ever sees it."""
    path, _ = queued_message(inbox, msg_id, via=via)
    try:
        path.unlink()
    except FileNotFoundError:   # consumed between the check and now
        raise _gone("message") from None
