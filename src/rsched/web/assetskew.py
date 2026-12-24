"""ASSET/PROCESS SKEW — is the checkout serving `/static` still the build this process booted
with? (F696)

`app.mount("/static", StaticFiles(directory=STATIC_DIR))` serves the console's javascript and CSS
LIVE FROM DISK, while every Python object in this process stays at the build it imported at boot.
A release that lands mid-day therefore puts NEW assets in front of an OLD process, with nothing
versioning the one against the other — and FastAPI/pydantic drops an unknown multipart field
SILENTLY (no 422), so the browser's new form fields were accepted-and-discarded.

That is the operator's R2546: 'i set up everything on the conversation creation page and yet once
the conversation was started, most of the settings were gone and i had to do it again.' Every
layer was right at HEAD — the composer sent all 17 fields and `ComposerForm` declared all 17 —
but the daemon serving that console had booted at 07:34:53, both halves landed together at 08:47
in commit 392379ec, and the conversation was created at 13:42:08, inside the window.

WHY THE COMPARISON LIVES HERE, ON THE SERVER. Neither half of the browser's side can see it.
Nothing in an asset says which build it came from, so the console cannot name the build it is
running; and the process never restarted during the F696 window, so `/api/status`'s `build` never
changed either — a console comparing successive readings of it would have seen nothing all day.
The server is the only party holding BOTH facts: the stamp it read at boot, and the stamp the
checkout is at now. So it compares them and publishes the verdict, and the console renders it
(`static/components/skewbanner.js`).

Stamped asset URLs were the other candidate and were rejected for this tree: the console is
plain ES modules importing each other by absolute path (`import { api } from "/static/api.js"`,
146 files), so a query string on the entry point cannot reach the imports below it. Pinning
assets to the build would mean rewriting every import specifier at serve time or introducing a
bundler — a build step this repo does not have — to tell the operator something one boolean on a
status payload he already polls can tell him.

Sibling: `rsched.engine.loop.buildskew` (F677) is the same release landing mid-RUN, against held
PYTHON objects reached through lazy imports. This module is the ASSET half, which was not
versioned against the process at all.
"""

from __future__ import annotations

import time
from pathlib import Path

#: How long one live stamp read is reused. `/api/status` is polled by every open tab every 30 s
#: and by Settings' restart watch every 2 s, so an uncached `git log` per request would add a
#: subprocess to the console's quietest loop. Ten seconds is far inside the horizon that matters
#: (a human noticing a banner) and makes the stamp at most one read per status burst.
STAMP_TTL_S = 10.0

#: (read at, stamp, commit seen) of the last live read — the cache `disk_stamp` keeps. A one-slot
#: LIST rather than a rebound module global: the value is mutated in place, so no function needs
#: a `global` statement (ruff PLW0603) and there is exactly one cache for the process. The third
#: field is what makes the TTL a FLOOR rather than the only guard: while HEAD still names that
#: commit the stamp cannot have changed, so no `git log` is spawned at all.
_cached: list[tuple[float, str, str]] = []


def read_stamp(repo: Path | None) -> str:
    """Short commit + date of the checkout at `repo` ('46e48e3 2026-07-13'), '' if unknown.

    Uncached and best-effort: a deployment that is not a git checkout, or one whose git is
    unusable, has no stamp — and no stamp must never read as a skew (see `stamps_skewed`).
    """
    if not repo:
        return ""
    try:
        from rsched.git.libgit import git

        out = git(repo, "log", "-1", "--format=%h %cs")
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def head_commit(repo: Path | None) -> str:
    """The 40-char commit `repo`'s HEAD names, read from the ref FILES — '' if that fails.

    Pure file reads, no subprocess: HEAD is either a detached sha or `ref: refs/heads/<name>`,
    whose target is a loose file or a line of `packed-refs`. This is only a CHANGE DETECTOR for
    `disk_stamp` — it never becomes the published stamp, so a layout it cannot read (a worktree's
    `.git` file, a ref backend that is not files) costs nothing but the fork it would have saved.
    """
    if not repo:
        return ""
    try:
        head = (repo / ".git" / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return head
        ref = head[5:].strip()
        loose = repo / ".git" / ref
        if loose.exists():
            return loose.read_text(encoding="utf-8").strip()
        for line in (repo / ".git" / "packed-refs").read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + ref):
                return line.split(" ", 1)[0]
    except Exception:
        return ""
    return ""


def disk_stamp(repo: Path | None) -> str:
    """`read_stamp` for the LIVE checkout, at most once per `STAMP_TTL_S` — and NOT EVEN THEN
    while HEAD has not moved.

    The TTL alone bounds how OFTEN the fork happens, never that it happens: `/api/status` is
    polled every 2 s by Settings' restart watch, so a quiet checkout still paid a `git log`
    subprocess every 10 s forever. On a host whose memory is under pressure that fork is not
    free — the daemon's pages have to come back from swap before the child can exec, which turns
    a millisecond into seconds, and the endpoint the console polls most is where it shows. So the
    cheap file read decides first: same commit as the cached reading means the stamp cannot have
    changed, and the fork is skipped however old the cache is. The CHANGELOG entry for this
    change carries the measurements.
    """
    now = time.monotonic()
    commit = head_commit(repo)
    if _cached:
        at, stamp, seen = _cached[0]
        if commit and seen:
            if commit == seen:
                return stamp      # HEAD has not moved: the stamp cannot have changed
        elif now - at < STAMP_TTL_S:
            return stamp          # no commit to compare against: the TTL is the only guard
    stamp = read_stamp(repo)
    _cached[:] = [(now, stamp, commit)]
    return stamp


def forget_disk_stamp() -> None:
    """Drop the cached live stamp — the next read goes to disk.

    For tests, and for any caller that wants the current truth rather than a reading up to
    `STAMP_TTL_S` old.
    """
    _cached.clear()


def stamps_skewed(booted: str, disk: str) -> bool:
    """Has the checkout moved under the process? Only ever true when BOTH stamps are known.

    An unknown stamp is not evidence of anything, and a banner nobody can clear is worse than no
    banner: a deployment without git would otherwise accuse itself of skew forever.
    """
    return bool(booted) and bool(disk) and booted != disk


def status_fields(repo: Path | None, booted: str) -> dict:
    """The two keys `/api/status` publishes for the console: the live stamp, and the verdict."""
    disk = disk_stamp(repo)
    return {"disk_build": disk, "build_skew": stamps_skewed(booted, disk)}
