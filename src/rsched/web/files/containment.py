"""Opening and serving a file proven to lie under the directories it may come from.

Containment is proven on what was opened, never on the path alone. A file the console serves
sits where a jailed util may write, and that util may hold the routine token that reads these
routes: a check made before the open can be raced by swapping a directory for a symlink, and the
console would read for the util a file its own jail forbids.
"""

from __future__ import annotations

import mimetypes
import os
import stat
from collections.abc import Sequence
from pathlib import Path

from fastapi.responses import FileResponse
from starlette.types import Receive, Scope, Send

#: Every served file is never cached: a run rewrites a deliverable in place under the same name,
#: and a client's cached copy would hide the new one while the run records it as delivered.
NO_STORE = {"Cache-Control": "no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}


def open_beneath(path: Path, roots: Sequence[Path], flags: int) -> int:
    """`os.open(path, flags)`, kept only when the kernel's own name for the opened descriptor
    lies under one of `roots`; PermissionError otherwise, nothing left open.
    """
    fd = os.open(path, flags | os.O_CLOEXEC)
    try:
        opened = Path(f"/proc/self/fd/{fd}").readlink()
        if not any(opened.is_relative_to(root.resolve()) for root in roots):
            raise PermissionError(f"{path} resolves outside "
                                  f"{', '.join(str(r) for r in roots)}")
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_within(path: Path, roots: Sequence[Path]) -> int:
    """A read-only descriptor for the regular file at `path`, proven to lie under one of
    `roots`; OSError otherwise. Non-blocking, so a FIFO swapped in by a util is refused rather
    than holding a worker forever. The caller owns the descriptor.
    """
    fd = open_beneath(path, roots, os.O_RDONLY | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise PermissionError(f"{path} is not a regular file")
    return fd


class _OpenedFileResponse(FileResponse):
    """Streams an already vetted descriptor through `/proc/self/fd`, which never goes back
    through the path a util can rearrange, and closes it once the response is over: sent,
    HEAD-only, or cut off by a client that went away.
    """

    def __init__(self, fd: int, *, filename: str, media_type: str) -> None:
        super().__init__(f"/proc/self/fd/{fd}", filename=filename, media_type=media_type,
                         headers=NO_STORE, stat_result=os.fstat(fd))
        self._fd = fd

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            os.close(self._fd)


def file_response(fd: int, name: str, *, default_media: str) -> FileResponse:
    """Serve the file behind `fd` (from `open_within`) raw and never cached, its type guessed
    from `name`. Takes ownership of the descriptor.
    """
    media = mimetypes.guess_type(name)[0] or default_media
    return _OpenedFileResponse(fd, filename=name, media_type=media)
