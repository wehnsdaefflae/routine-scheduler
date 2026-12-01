"""IMAGE/CHECKOUT SKEW — is the container this daemon runs in built from the Dockerfile the
checkout now holds? (goal b9)

The engine image carries the environment and nothing else: no app code, no state, no secrets
(the source repo, config, `~/.credentials`, `~/routines` and the library repo are all bind-mounted,
so the container is disposable). That is what makes it cheap to rebuild — and it is also why a
container can outlive the image it was started from with nothing anywhere saying so. A
dependency, a tool or a binary added to the Dockerfile is NOT in the running container until
somebody rebuilds and recreates it, and until then every layer reads as correct: the Dockerfile
installs the thing, the lock records it, the tests are green.

That gap cost two decided items their delivery. One declared `psutil` and locked it with nothing
importing it, exactly as ordered, because a rebuild syncs from the lock and an importer cannot go
first; the other was to build a micro-VM root share against `virtiofsd`, which the engine image
now installs. Both were shipped and inert, and the only way a run could find out was to probe
PATH for a binary and guess what its absence meant. The operator's instruction when he ordered
the rebuild: *ship a status line that says which image the live container runs, so no run has to
probe PATH*.

WHY THE COMPARISON LIVES HERE, ON THE SERVER — the same reason `web/assetskew.py` gives for the
asset half. Neither side can see it alone. The container knows what it was built from only if the
build wrote it down, and the checkout knows what it would build now; the server is the one party
holding both. So the image bakes a digest of the Dockerfile it was built from, this module reads
that baked stamp and digests the checkout's Dockerfile, and `/api/status` publishes the pair with
the verdict.

WHAT A DIGEST OF THE DOCKERFILE BUYS, and what it does not. It answers the question that was
actually asked — would a rebuild produce a different environment than the one running? — without
a Docker daemon, a registry read or a label lookup, none of which a daemon in a container can do.
It does NOT name an image id: two builds of one Dockerfile differ if an unpinned upstream moved,
which is precisely why every image this build reads is pinned by digest (`tests/test_deploy_image.py`
holds that). A changed Dockerfile is the condition worth a banner; an identical one that was
rebuilt anyway is not.

An unknown stamp is never evidence of skew. A deployment that is not containerized at all has no
baked stamp, and a daemon that cannot read the checkout has no disk digest — in both cases the
verdict is False, the same rule `assetskew.stamps_skewed` follows, and for the same reason: a
banner nobody can clear is worse than no banner.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

#: Where the image writes its own stamp, and where this module looks for it. A fixed absolute
#: path rather than an env var: an env var is settable by whoever starts the container, which
#: would let a stale container claim to be a fresh one.
STAMP_PATH = Path("/opt/rsched-image/dockerfile.sha256")

#: The env var that OVERRIDES the stamp path, for tests only. Named so a reader of a status
#: payload can tell a test fixture from a real deployment.
STAMP_PATH_ENV = "RSCHED_IMAGE_STAMP_PATH"


def stamp_path() -> Path:
    """The stamp file this process reads — `STAMP_PATH`, or the test override."""
    override = os.environ.get(STAMP_PATH_ENV)
    return Path(override) if override else STAMP_PATH


def digest_text(text: str) -> str:
    """The digest form this module publishes: `sha256:` + the first 12 hex, over UTF-8 bytes.

    Short because it is read by eye in a status payload and compared for equality, never used as
    a cryptographic commitment — the Dockerfile it digests is in git, which already holds that.
    """
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def baked_stamp() -> str:
    """What the IMAGE recorded at build time, '' if this deployment has no stamp.

    Best-effort by construction: no stamp file (not containerized, or an image built before the
    build stamped itself) and an unreadable one both read as unknown, never as a skew.
    """
    try:
        return stamp_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def disk_digest(repo: Path | None) -> str:
    """The digest of the Dockerfile the CHECKOUT holds now, '' if it cannot be read.

    Uncached: `/api/status` is polled often, but this is one small read of one file already in
    the page cache, where the asset half needs a `git log` subprocess and therefore a TTL.
    """
    if not repo:
        return ""
    try:
        return digest_text((repo / "Dockerfile").read_text(encoding="utf-8"))
    except OSError:
        return ""


def stamps_skewed(baked: str, disk: str) -> bool:
    """Would a rebuild change the environment? Only ever true when BOTH digests are known."""
    return bool(baked) and bool(disk) and baked != disk


def status_fields(repo: Path | None) -> dict:
    """The three keys `/api/status` publishes: the running image, the checkout, the verdict."""
    baked = baked_stamp()
    disk = disk_digest(repo)
    return {"image_stamp": baked, "image_dockerfile_digest": disk,
            "image_skew": stamps_skewed(baked, disk)}
