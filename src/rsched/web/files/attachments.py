"""The one saver of uploaded message attachments, for every channel that takes a file: a
conversation message, a run-page message and a routine-page inbox message.

Uploads land in `attachments/` of the dir the message belongs to — the run's working dir — so
the recorded relative paths resolve for the run's own `read_file` and `view_image`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from fastapi import HTTPException, UploadFile

from rsched.core.ids import run_ts

MAX_ATTACHMENTS_PER_MESSAGE = 16
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
_CHUNK_BYTES = 1 << 20


async def save_attachments(base_dir: Path, files: Sequence[UploadFile] | None) -> list[str]:
    """Store one message's uploads under timestamped, safe basenames and return their paths
    relative to `base_dir`. 413 past either cap; two files of one name get a numbered suffix.
    """
    files = files or []
    if len(files) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise HTTPException(413, f"at most {MAX_ATTACHMENTS_PER_MESSAGE} attachments "
                                 "per message")
    rels: list[str] = []
    stamp = run_ts()
    for i, upload in enumerate(files):
        name = Path(upload.filename or f"file-{i}").name
        base = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or f"file-{i}"
        rel, n = f"attachments/{stamp}-{base}", 2
        while (base_dir / rel).exists():
            rel, n = f"attachments/{stamp}-{n}-{base}", n + 1
        (base_dir / "attachments").mkdir(exist_ok=True)
        await _stream_to(base_dir / rel, upload, base)
        rels.append(rel)
    return rels


async def _stream_to(dest: Path, upload: UploadFile, label: str) -> None:
    """Write one upload in chunks, so an oversized body is refused before it fills memory; a
    refused file leaves nothing behind.
    """
    written = 0
    try:
        with dest.open("wb") as out:
            while chunk := await upload.read(_CHUNK_BYTES):
                written += len(chunk)
                if written > MAX_ATTACHMENT_BYTES:
                    raise HTTPException(413, f"attachment {label!r} exceeds "
                                             f"{MAX_ATTACHMENT_BYTES // (1024 * 1024)}MB")
                out.write(chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
