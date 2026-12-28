"""The suspended machine on disk, good for one use. Its marker says so: written last, removed
before a restore begins, because old memory over disks that moved on would corrupt them.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass

from .config import Environment, Settings, sync_dir, write_private


@dataclass(frozen=True)
class Marker:
    """What a snapshot is of. `booted_at` is the clean boot its memory descends from."""

    image: str
    memory_mb: int
    cpus: int
    booted_at: float
    saved_at: float
    version: int = 1


class Snapshot:
    """The snapshot directory and its marker `READY.json`."""

    def __init__(self, env: Environment) -> None:
        self.env = env
        self.path = env.state / "snapshot"
        self._marker = self.path / "READY.json"

    def image_id(self) -> str:
        """The image this container carries, as its build stamped it."""
        return (self.env.image / "image-id").read_text(encoding="utf-8").strip()

    def marker(self) -> Marker | None:
        """What is saved, or None for nothing that may be restored."""
        try:
            return Marker(**json.loads(self._marker.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None

    def unusable(self, settings: Settings, now: float) -> str:
        """Why the machine must boot clean, or "" when the snapshot fits it."""
        marker = self.marker()
        if marker is None or marker.version != 1:
            return "there is no snapshot"
        if marker.image != self.image_id():
            return "the image changed"
        if (marker.memory_mb, marker.cpus) != (settings.memory_mb, self.env.cpus):
            return "the machine's size changed"
        if not 0 <= now - marker.booted_at < settings.fresh_boot_h * 3600:
            return f"its last clean boot is more than {settings.fresh_boot_h} h ago"
        return ""

    def prepare(self) -> None:
        """An empty, private directory for the hypervisor to write to."""
        self.discard()
        self.path.mkdir(parents=True, mode=0o700)

    def seal(self, marker: Marker) -> None:
        """Declare what the hypervisor wrote restorable."""
        for file in self.path.iterdir():
            file.chmod(0o600)
        write_private(self._marker, json.dumps(asdict(marker)))

    def claim(self) -> Marker | None:
        """The marker, now gone from the disk: whatever follows, nobody restores this again."""
        marker = self.marker()
        self._marker.unlink(missing_ok=True)
        if self.path.is_dir():
            sync_dir(self.path)
        return marker

    def discard(self) -> None:
        """Delete it, the marker first."""
        self.claim()
        shutil.rmtree(self.path, ignore_errors=True)
