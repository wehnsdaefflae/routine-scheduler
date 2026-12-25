"""Whether what is running is still what the checkout holds: the build of this process, and the
Dockerfile of the container it runs in.

`/static` is served live from disk while every Python object here stays at the build it booted
with, and a container outlives its Dockerfile while every file in the checkout reads as current.
Only the server sees both sides of either comparison, so it makes them, and `/api/status` publishes
the verdicts. An unknown side is never a skew: a warning nobody can clear is worse than none.
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

from rsched.git import libgit


def stamps_skewed(running: str, disk: str) -> bool:
    """Whether the checkout moved on from what is running; False while either side is unknown."""
    return bool(running) and bool(disk) and running != disk


# -- the build ----------------------------------------------------------------------------------

#: How long a live stamp is reused when HEAD cannot be read as a file. Every open tab polls
#: `/api/status`, and each read of the stamp is a git subprocess.
STAMP_TTL_S = 10.0

#: The last live reading, as (read at, stamp, HEAD's commit then); empty before the first.
_cached: list[tuple[float, str, str]] = []


def read_stamp(repo: Path | None) -> str:
    """The checkout's short commit and its date, read uncached; '' when it has none."""
    if not repo:
        return ""
    try:
        out = libgit.git(repo, "log", "-1", "--format=%h %cs")
    except Exception:
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def head_commit(repo: Path | None) -> str:
    """The commit HEAD names, read from the ref FILES; '' for a layout it cannot read (a worktree's
    `.git` file, packed differently). Only a change detector for `disk_stamp`, so that a quiet
    checkout costs no subprocess: an '' costs the fork it would have saved, nothing else.
    """
    if not repo:
        return ""
    git_dir = repo / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return head
        ref = head.removeprefix("ref: ").strip()
        if (git_dir / ref).exists():
            return (git_dir / ref).read_text(encoding="utf-8").strip()
        packed = (git_dir / "packed-refs").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""
    return next((line.split(" ", 1)[0] for line in packed.splitlines()
                 if line.endswith(" " + ref)), "")


def disk_stamp(repo: Path | None) -> str:
    """`read_stamp` of the live checkout, cached for as long as HEAD names the same commit, or for
    `STAMP_TTL_S` when HEAD cannot be read.
    """
    now = time.monotonic()
    commit = head_commit(repo)
    if _cached:
        at, stamp, seen = _cached[0]
        if commit and seen:
            if commit == seen:
                return stamp
        elif now - at < STAMP_TTL_S:
            return stamp
    stamp = read_stamp(repo)
    _cached[:] = [(now, stamp, commit)]
    return stamp


def forget_disk_stamp() -> None:
    """Drop the cached stamp, so the next read goes to disk."""
    _cached.clear()


def build_fields(repo: Path | None, booted: str) -> dict:
    """What `/api/status` says about the build: the live stamp, and whether it left `booted`."""
    disk = disk_stamp(repo)
    return {"disk_build": disk, "build_skew": stamps_skewed(booted, disk)}


# -- the container image ------------------------------------------------------------------------

#: Where the image writes its own stamp (the Dockerfile spells the same path). Fixed, so that a
#: stale container is not configured into claiming to be a fresh one.
IMAGE_STAMP_PATH = Path("/opt/rsched-image/dockerfile.sha256")

#: Overrides `IMAGE_STAMP_PATH`, for tests only.
IMAGE_STAMP_PATH_ENV = "RSCHED_IMAGE_STAMP_PATH"


def image_stamp_path() -> Path:
    override = os.environ.get(IMAGE_STAMP_PATH_ENV)
    return Path(override) if override else IMAGE_STAMP_PATH


def digest_text(text: str) -> str:
    """`sha256:` and the first 12 hex digits — short because it is read by eye in a status
    payload and compared for equality, never used as a commitment.
    """
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def baked_stamp() -> str:
    """What the image recorded at build time; '' (unknown) when there is no readable stamp, as in
    a deployment without a container.
    """
    try:
        return image_stamp_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def dockerfile_digest(repo: Path | None) -> str:
    """The digest of the checkout's Dockerfile; '' (unknown) when it cannot be read."""
    if not repo:
        return ""
    try:
        return digest_text((repo / "Dockerfile").read_text(encoding="utf-8"))
    except OSError:
        return ""


def image_fields(repo: Path | None) -> dict:
    """What `/api/status` says about the container: the running image, the checkout, the verdict."""
    baked = baked_stamp()
    disk = dockerfile_digest(repo)
    return {"image_stamp": baked, "image_dockerfile_digest": disk,
            "image_skew": stamps_skewed(baked, disk)}
