"""MIGRATION(expires=2027-02-01): one-shot removal of the retired `screen_claims` key.

An unknown key fails `rsched validate` and shows as a problem on the routine's page, and no console
edit can remove one: a patch writes values and refuses names it does not know. The line is cut
from the file's text, so the rest of the document stays as its owner wrote it.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from rsched.core.paths import atomic_write, read_yaml
from rsched.git import libgit

from . import changelog

log = logging.getLogger(__name__)

KEY = "screen_claims"
_LINE = re.compile(rf"^{KEY}[ \t]*:.*(?:\n|\Z)", re.MULTILINE)
_MESSAGE = f"routine.yaml: the retired key {KEY} is removed"


def migrate_retired_setting(routines_home: Path) -> list[str]:
    """Drop the key from every routine's `routine.yaml`, commit and record each change, and return
    the slugs changed. A file that cannot be read or written is logged and left: it must not stop
    the boot.
    """
    changed = []
    for path in sorted(Path(routines_home).glob("*/routine.yaml")):
        try:
            text = path.read_text(encoding="utf-8")
            kept = _LINE.sub("", text)
            if kept == text:
                continue
            before = read_yaml(path, {})
            atomic_write(path, kept)
        except Exception as exc:                  # one bad file must not stop the boot
            log.warning("could not drop %s from %s: %s", KEY, path, exc)
            continue
        slug = path.parent.name
        libgit.commit(path.parent, _MESSAGE, routines_home=Path(routines_home),
                      paths=[path.name], only=True)
        changelog.record(routines_home, slug, fields=[KEY], before=before, after={},
                         via=_MESSAGE, message=_MESSAGE)
        changed.append(slug)
    return changed
