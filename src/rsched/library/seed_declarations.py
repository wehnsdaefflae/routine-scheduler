"""Which live library documents DECLARE something else than their seed: detected, never fixed.

Most of a document is the operator's text, and the seed syncs never touch what is there. A few
frontmatter keys are a contract with the engine instead, and a stale one steers every run with
nothing to show for it. This compares those keys at boot and files one health row.

A divergence is `stale` (both declare the key, the values differ) or `missing` (only the seed
does). A key only the live copy declares is the operator's addition, and a document it lacks is
`seed_sync.py`'s question; neither is reported.
"""

from __future__ import annotations

import logging
from pathlib import Path

from rsched.core.frontmatter import parse_lenient
from rsched.core.paths import repo_root
from rsched.health.log import filed_within, log_health_event

from .seed_sync import SEED_DOC_KINDS

log = logging.getLogger(__name__)

EVENT = "seed_declarations_stale"
#: A divergence stands until somebody changes a file, so its row is filed once per window: per
#: boot it would count daemon restarts.
REPEAT_AFTER_H = 24

#: The frontmatter keys the ENGINE reads by name, per document kind — the only ones compared.
#: Every other key, and every kind with no frontmatter, is the operator's to edit freely.
DECLARED_KEYS: dict[str, tuple[str, ...]] = {
    "rules": ("assists", "requires"),
    "permissions": ("requires",),
}

STALE = "stale"
MISSING = "missing"


def _declarations(path: Path, keys: tuple[str, ...]) -> dict:
    """The values this file declares for `keys`; none for a file that does not read or parse,
    which is another health event's subject.
    """
    try:
        meta, _ = parse_lenient(path.read_text(encoding="utf-8"))
    except OSError:
        return {}
    return {key: meta[key] for key in keys if key in meta}


#: Fields inside a declared ENTRY that are prose for the model rather than wiring for the
#: engine. They are compared as present-or-absent and never by their words: the seed holds them
#: deliberately generic — carrying no instance's routine names, because nothing bound to one
#: instance belongs in a seed — while a live library's say who does the work here. So their
#: texts differ by design, the add-only sync can never converge them, and comparing them files
#: the same row every night until a real rewiring arrives inside noise nobody reads.
PROSE_FIELDS = ("line",)


def _entry_shape(item: dict) -> dict:
    """One entry as the comparison reads it: wiring by value, prose by presence."""
    return {key: (bool(str(value).strip()) if key in PROSE_FIELDS else value)
            for key, value in item.items() if key != "id"}


def _comparable(value: object) -> object:
    """The value as a comparison may use it. Entries that carry an id are read by id and never
    by position, so their order is no difference; any other list is compared as written.
    """
    if isinstance(value, list) and value and all(
            isinstance(item, dict) and item.get("id") for item in value):
        return {str(item["id"]): _entry_shape(item) for item in value}
    return value


def divergences(libraries_home: Path, *, seed_root: Path | None = None) -> list[dict]:
    """One row per (document, key) that differs, ordered by kind, file and key: `{doc:
    "rules/x.md", key, kind: "stale"|"missing", seed: <value>, live: <value, absent when
    missing>}`.
    """
    root = seed_root or (repo_root() / "library-seed")
    rows: list[dict] = []
    for kind, pattern in SEED_DOC_KINDS:
        keys = DECLARED_KEYS.get(kind, ())
        if not keys:
            continue
        for seed_file in sorted((root / kind).glob(pattern)):
            live_file = libraries_home / kind / seed_file.name
            if not live_file.exists():
                continue
            live = _declarations(live_file, keys)
            for key, seeded in _declarations(seed_file, keys).items():
                row = {"doc": f"{kind}/{seed_file.name}", "key": key}
                if key not in live:
                    rows.append({**row, "kind": MISSING, "seed": seeded})
                elif _comparable(live[key]) != _comparable(seeded):
                    rows.append({**row, "kind": STALE, "seed": seeded, "live": live[key]})
    return rows


def report(libraries_home: Path, *, routines_home: Path, seed_root: Path | None = None) -> int:
    """File one health row naming this boot's divergences; returns how many there are. Run after
    the seed syncs, so it describes the library the daemon is about to serve.
    """
    try:
        rows = divergences(libraries_home, seed_root=seed_root)
        if rows and not filed_within(routines_home, EVENT, "", REPEAT_AFTER_H):
            log_health_event(routines_home, EVENT, routine="", run_id="", detail=detail(rows),
                             docs=len(rows), keys=sorted({str(row["key"]) for row in rows}))
        return len(rows)
    except Exception:            # pragma: no cover - a detector may never fail a boot
        log.warning("seed declaration check skipped", exc_info=True)
        return 0


def detail(rows: list[dict]) -> str:
    """The health row's one line. It names every document and key, because a count alone does not
    say which declaration the engine is obeying against the seed's intent.
    """
    named = ", ".join(f"{row['doc']}:{row['key']} ({row['kind']})" for row in rows)
    one = len(rows) == 1
    return (f"{len(rows)} live library declaration{'' if one else 's'} "
            f"{'differs' if one else 'differ'} from the seed's: {named}")
