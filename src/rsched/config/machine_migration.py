"""MIGRATION(expires=2027-02-01): one-shot move of an instance onto the one virtual machine.

An unknown key of `config.yaml` is a problem line at every load, and the console can remove none,
so the settings nothing reads are cut from the file's text and the rest stays as its owner wrote it.
A `routine.yaml` loses the grant of a credential that opens nothing. The live library takes the
released text of the documents that describe the retired desktop: the seed sync only adds, so it
would leave a `desktop` util that asks for a token nobody holds and a broker nobody runs.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml

from rsched.core.paths import (
    atomic_write,
    atomic_write_yaml,
    config_file,
    file_lock,
    read_yaml,
    repo_root,
)
from rsched.git import libgit

from . import changelog

log = logging.getLogger(__name__)

#: Top-level settings of `config.yaml` that nothing reads.
DEAD_KEYS = ("vm_isolation", "desktop_broker_url")
#: Where screens are served from, under its old name; the address with it, where it is the pinned
#: one of the container that is gone.
_OLD_VIEW, _VIEW = "desktop_view_url", "machine_view_url"
_OLD_HOST, _HOST = "172.30.7.20", "172.30.7.21"
#: The grant rows that lost their object.
DEAD_GRANTS = ("secret:DESKTOP_VM_TOKEN",)
#: Library documents whose released text replaces the live one: (seed, live path, what only the
#: retired text says). A live document without that phrase was moved already, or is the owner's own.
SUPERSEDED = (
    ("util-seed/utils/desktop/main.py", "utils/desktop/main.py", "DESKTOP_VM_TOKEN"),
    ("library-seed/permissions/desktop-sessions.md", "permissions/desktop-sessions.md",
     "# permission: desktop-sessions — work on this routine's own desktop"),
)
_LIBRARY_MESSAGE = "migration: the desktop documents describe the one virtual machine"
_MESSAGE = "routine.yaml: the grant of the retired desktop token is removed"


def _line(*keys: str) -> re.Pattern[str]:
    return re.compile(rf"^(?:{'|'.join(keys)})[ \t]*:.*(?:\n|\Z)", re.MULTILINE)


def _renamed(line: re.Match[str]) -> str:
    return line[0].replace(_OLD_VIEW, _VIEW, 1).replace(f"//{_OLD_HOST}:", f"//{_HOST}:")


def _is_the_same_document(text: str, kept: str) -> bool:
    """Does the rewritten text still say what the original said, minus the keys that went?

    The rewrite is by LINE, and a line is not a YAML value: `desktop_view_url: >` with indented
    continuation lines, or a quoted address wrapped over two, loses its key and keeps its
    orphaned remainder — which makes the whole document unparseable. A config that does not
    parse loads as the DEFAULTS (`lenient.py`), and the default `token` is empty, which turns
    authentication off (`web/auth.py`). So the result is read back before it is written, and a
    rewrite that changed anything but the keys this migration retires is abandoned.
    """
    try:
        before, after = yaml.safe_load(text), yaml.safe_load(kept)
    except yaml.YAMLError:
        return False
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    want = {key: value for key, value in before.items() if key not in (*DEAD_KEYS, _OLD_VIEW)}
    if _OLD_VIEW in before and _VIEW not in before:
        moved = before[_OLD_VIEW]
        want[_VIEW] = (moved.replace(f"//{_OLD_HOST}:", f"//{_HOST}:")
                       if isinstance(moved, str) else moved)
    return after == want


def migrate_server_config(path: Path | None = None) -> bool:
    """Bring the instance's config file onto the machine's settings; True when it was rewritten. A
    file that cannot be read or written is logged and left: it must not stop the boot. So is one
    whose rewrite would say anything but what its owner wrote, minus the retired keys.
    """
    path = path or config_file()
    try:
        with file_lock(path.with_suffix(".lock")):
            text = path.read_text(encoding="utf-8")
            kept = _line(*DEAD_KEYS).sub("", text)
            # an address already set under the new name is the newer one
            kept = _line(_OLD_VIEW).sub("" if _line(_VIEW).search(kept) else _renamed, kept)
            if kept == text:
                return False
            if not _is_the_same_document(text, kept):
                log.warning("%s was left as it is: cutting the retired settings from its text "
                            "would have changed what it says — remove them by hand", path)
                return False
            atomic_write(path, kept)
    except Exception as exc:                      # one bad file must not stop the boot
        log.warning("could not bring %s onto the machine's settings: %s", path, exc)
        return False
    return True


def migrate_library(libraries_home: Path, *, routines_home: Path) -> list[str]:
    """Bring the live library's desktop documents onto the machine and commit them; returns the
    paths changed. A document the library lacks stays absent. The replaced text is in the library's
    history, so the caller first commits what is uncommitted. One that fails is logged and left.
    """
    changed = []
    for seed, rel, retired in SUPERSEDED:
        live = libraries_home / rel
        try:
            if not live.is_file() or retired not in live.read_text(encoding="utf-8"):
                continue
            atomic_write(live, (repo_root() / seed).read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as exc:    # one bad file must not stop the boot
            log.warning("could not bring %s onto the machine: %s", live, exc)
            continue
        changed.append(rel)
    if changed:
        log.warning("library: %s now describe the machine", ", ".join(changed))
        libgit.commit(libraries_home, _LIBRARY_MESSAGE, routines_home=routines_home,
                      paths=changed)
    return changed


def migrate_grants(routines_home: Path, *others: Path) -> list[str]:
    """Drop the dead grant rows from every `routine.yaml` below the homes, allowed or denied, commit
    each where it is versioned, and return the directories changed as `<home>/<slug>`. A routine's
    change is recorded too. A file that cannot be read or written is logged and left.
    """
    changed = []
    for home in map(Path, (routines_home, *others)):
        for path in sorted(home.glob("*/routine.yaml")):
            try:
                raw = read_yaml(path, {})
                grants = raw.get("grants") if isinstance(raw, dict) else None
                if not isinstance(grants, dict) or not any(row in grants for row in DEAD_GRANTS):
                    continue
                left = {row: value for row, value in grants.items() if row not in DEAD_GRANTS}
                atomic_write_yaml(path, {**raw, "grants": left})
            except Exception as exc:              # one bad file must not stop the boot
                log.warning("could not drop the retired grants from %s: %s", path, exc)
                continue
            libgit.commit(path.parent, _MESSAGE, routines_home=Path(routines_home),
                          paths=[path.name], only=True)
            if home == Path(routines_home):
                changelog.record(home, path.parent.name, fields=["grants"], before=raw,
                                 after={"grants": left}, via=_MESSAGE, message=_MESSAGE)
            changed.append(f"{home.name}/{path.parent.name}")
    return changed
