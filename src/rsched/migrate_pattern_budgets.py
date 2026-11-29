"""One-shot boot migration: the retired child-budget key names leave the INSTALLED settings
patterns and any routine minted from one — MIGRATION(expires=2026-12-31).

D241 increment 2 renamed `max_subruns` / `max_subrun_depth` to `max_child_runs` /
`max_child_depth`. `migrate_child_budgets` carried that rename into every `routine.yaml` under
the three homes and was deleted as converged (`4fef5921`) — but it never touched
`<libraries_home>/patterns/*.yaml`, and `bootstrap.sync_seed_library_docs` is add-only at the
FILE level, so content drift in a document the live library already holds never converges. All
12 installed patterns therefore still spelled the retired names seven weeks after the rename,
while `library-seed/patterns/` had carried the new ones all along.

WHY THIS IS LOAD-BEARING rather than tidy — the same reason the first migration was.
`config/routine_scrub` DROPS a budget key it does not know, with a problem line, and does not
crash. `patterns/apply.routine_yaml` copies a pattern's `budgets` block into the new routine's
own `routine.yaml` verbatim. So a routine created from one of these patterns is WRITTEN with a
retired key, the loader drops it at every load, and that budget silently becomes the DEFAULT:
`instance-auditor` and `instance-builder` lose a deliberate 12 child runs down to 8, and
`mirror-sync` — which sets 0 to say "this routine spawns nothing" — gets 8. The only evidence is
a problem line in a loader nobody reads, which is a worse failure than an error.

It has already happened on this instance: `science-freebie-hunter` was created from
`watcher` after the first migration had converged, so it carries both retired keys in its own
config and both advisories in its loader.

WHAT IT REWRITES: a `budgets:` key NAME, matched as a whole word on a `key:` line, in the
installed patterns and in `routine.yaml` under the routines, conversations and background homes —
the first migration's scope, re-run because a pattern left stale kept minting fresh copies after
that migration had converged. Like the first one it rewrites the FILE TEXT rather than re-dumping
parsed YAML: these are documents people read, with their comments and their ordering in them, and
a load/dump round trip discards every comment in the file. A key named inside prose is left alone.

Runs at daemon boot; records what it changed in `.control/migrations/pattern-budgets.json`;
while that record exists it does nothing. The pattern edits are committed to the live library's
own history, as `seed_assists` commits its own — a change nobody can see in a diff is a change
nobody can review.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from . import libgit
from .ids import now_iso
from .paths import atomic_write, atomic_write_json

log = logging.getLogger("rsched.migrate")

RECORD = Path(".control") / "migrations" / "pattern-budgets.json"

#: old key -> new key. Longest first: `max_subrun_depth` contains no `max_subruns`, but keeping
#: the order explicit means a later pair cannot be shadowed by an earlier prefix.
RENAMES: tuple[tuple[str, str], ...] = (
    ("max_subrun_depth", "max_child_depth"),
    ("max_subruns", "max_child_runs"),
)


def _rewrite(text: str) -> tuple[str, int]:
    """The rewritten text and how many key names were changed.

    Only a `key:` occurrence is renamed — the shape a budget entry actually has — so a comment
    or a summary that MENTIONS the old name is untouched, and a key cannot be rewritten inside
    a longer word.
    """
    count = 0
    for old, new in RENAMES:
        text, n = re.subn(rf"(?m)^(\s*){re.escape(old)}(\s*:)", rf"\1{new}\2", text)
        count += n
    return text, count


def _migrate_file(path: Path) -> int:
    """How many keys this file had renamed: 0 when there was nothing to do, -1 when it could
    not be read or written — a file to REPORT in the record rather than fail a boot over.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return -1
    updated, n = _rewrite(text)
    if not n:
        return 0
    try:
        atomic_write(path, updated)
    except OSError:
        return -1
    return n


def _pattern_files(libraries_home: Path) -> list[Path]:
    """Every installed settings pattern. A file that is no pattern at all is still rewritten:
    the key name is retired vocabulary wherever it is written, and the library lint owns the
    question of whether the document is otherwise sound.
    """
    home = Path(libraries_home) / "patterns"
    if not home.is_dir():
        return []
    return sorted(p for p in home.glob("*.yaml") if p.is_file())


def _routine_configs(home: Path) -> list[Path]:
    """Every routine's own config under one home — one level down, where a routine dir holds it."""
    root = Path(home)
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("*/routine.yaml") if p.is_file())


def run_migration(server) -> dict | None:
    """Rename the retired child-budget keys wherever they are still written, once.

    Returns the record it wrote, or None when the record already exists.
    """
    record_path = Path(server.routines_home) / RECORD
    if record_path.exists():
        return None
    # Read the homes with getattr and fail open: this runs at BOOT, before the app exists, and
    # the boot sequence is exercised with minimal server stand-ins that supply only the homes
    # the step under test needs. A home that is absent simply holds no files.
    libraries_home = getattr(server, "libraries_home", None)
    patterns = _pattern_files(Path(libraries_home)) if libraries_home else []
    configs: list[Path] = []
    for name in ("routines_home", "conversations_home", "background_home"):
        home = getattr(server, name, None)
        if home:
            configs.extend(_routine_configs(Path(home)))
    changed: list[str] = []
    keys = 0
    unwritable: list[str] = []
    for path in [*patterns, *configs]:
        n = _migrate_file(path)
        if n < 0:
            unwritable.append(str(path))
        elif n:
            changed.append(str(path))
            keys += n
    if libraries_home:
        _commit_patterns(Path(libraries_home), patterns, set(changed),
                         routines_home=Path(server.routines_home))
    record = {"ts": now_iso(), "files_changed": changed, "keys_renamed": keys,
              "unwritable": unwritable, "renames": [list(pair) for pair in RENAMES]}
    atomic_write_json(record_path, record)
    log.info("pattern-budgets migration: %d keys renamed in %d files (%d unwritable)",
             keys, len(changed), len(unwritable))
    return record


def _commit_patterns(libraries_home: Path, patterns: list[Path], changed: set[str], *,
                     routines_home: Path) -> None:
    """Commit the patterns this migration rewrote to the live library's history. A commit that
    does not land is logged and nothing else: the files are already correct on disk, and
    refusing the record over a git failure would re-run the rewrite at every boot.
    """
    rels = [f"patterns/{p.name}" for p in patterns if str(p) in changed]
    if not rels:
        return
    landed = libgit.commit(libraries_home,
                           "patterns: the child-budget rename the add-only seed sync cannot "
                           "carry (a retired budget key is DROPPED at load, so the value "
                           "silently becomes the default)",
                           routines_home=routines_home, paths=rels)
    if landed.failed:
        log.warning("pattern-budgets migration: library commit did not land: %s",
                    landed.describe())
