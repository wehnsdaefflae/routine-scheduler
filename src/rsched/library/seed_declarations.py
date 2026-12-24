"""Which live library doc's DECLARATIONS no longer match the seed's — read-only, at every boot.

`bootstrap.sync_seed_library_docs` is add-only at the FILE level, deliberately: these documents
are user-editable, so overwriting one would discard an operator's edit, and a seed doc whose
PROSE must change on a live instance is converted by a one-shot migration. That is right for
prose and wrong for the frontmatter keys the ENGINE reads by name — a permission's `requires:`,
a rule's `assists:`, a pattern's declarations. Those are a contract with the engine, not the
operator's text, and one file with one owner and one sync policy leaves the engine unable to
update its own half.

The cost is measured and recurring. `evidence-discipline` declared assists in the seed for three
releases while the live copy declared none, so three wired hook points fired against ZERO
candidates on this instance — a wired point is indistinguishable from a dead one, and a green
gate cannot see it, because the assists suite reads the seed directory and never the live
library. A permission's `requires:` naming utils that a consolidation had retired opened every
run of one routine with two FAIL rows; the same cause was found five separate times, weeks apart,
by different routines, plus a sixth time by the repo's own test.

`seed_assists.py` is the per-field answer for ONE key, carrying the seed's `assists:` entries
into the live library add-only per ENTRY. Its reasoning is general and its mechanism is not, and
nothing anywhere ANSWERS the prior question: how many live docs' declarations are stale right
now. `library_drift.py` + `daemon/watches/library_watch.py` answer a different one — they watch the
library's git HEAD for a revision that BREAKS a routine's capabilities. Neither compares seed
frontmatter against live frontmatter.

So this module is the DETECTOR and nothing else: it reads both copies, reports each divergence
with the doc, the key and both values, and changes nothing. Read-only is the whole scope — what
to do about a divergence (generalize the per-entry sync, report an operator edit as a conflict
rather than overwriting it) is a later decision, and it needs this number first.

## What counts as a divergence

Only the keys the engine READS, listed in `DECLARED_KEYS` per kind. A key the operator may
freely edit is not compared, and neither is any prose: the body never enters this comparison.

Three shapes, because they are three different facts:

* `stale` — both declare the key and the values differ. The live copy is what the engine obeys.
* `missing` — the seed declares it and the live copy does not. This is the shape that cost three
  releases of dead hook points.
* `extra` — the live copy declares it and the seed does not. NOT reported as a divergence: an
  operator (or a per-entry sync) may legitimately add a declaration the seed never carried, and
  reporting it would make every instance permanently dirty.

A doc absent from the live library is NOT a divergence either — the file sync owns that question,
and a doc the operator deleted must stay deleted.
"""

from __future__ import annotations

import logging
from pathlib import Path

from rsched.core.paths import repo_root
from rsched.health import health_cooldown

from .bootstrap import SEED_DOC_KINDS
from .library_docs import parse_lenient

log = logging.getLogger("rsched.library.seed_declarations")

#: The health event this module files. In the machine-checked `health_vocab.EVENTS`, documented
#: with the rest of the LIBRARY family in `health_vocab_library.py`.
EVENT = "seed_declarations_stale"

#: The frontmatter keys the ENGINE reads by name, per library doc kind — the only ones compared.
#: A key absent here is the operator's to edit freely. `requires:` is read by `grants.py` and
#: `library_docs`; `assists:` is the candidate list a hook point evaluates (`seed_assists.py`);
#: `expects:` and `utils:` are a pattern's own declarations.
DECLARED_KEYS: dict[str, tuple[str, ...]] = {
    "rules": ("assists", "requires"),
    "permissions": ("requires",),
    "patterns": ("requires", "utils", "expects"),
    "reminders": ("reach", "kind"),
}

#: What a divergence IS, in the two directions worth reporting (see the module docstring).
STALE = "stale"
MISSING = "missing"


def _declarations(path: Path, keys: tuple[str, ...]) -> dict:
    """The declared values this file carries for `keys` — {} for a file that will not parse.

    Lenient on purpose (`library_docs.parse_lenient`): a doc whose YAML an operator broke is
    `library_doc_unreadable`'s subject, not this one's, and a detector must never be the thing
    that fails a boot.
    """
    try:
        meta, _ = parse_lenient(path.read_text(encoding="utf-8"))
    except OSError:
        return {}
    return {key: meta[key] for key in keys if key in meta}


def _comparable(value: object) -> object:
    """A declaration's value in the shape a comparison may use — ORDER-INSENSITIVE for a list of
    id-carrying entries, which is what every entry-list declaration (`assists:`) is.

    Measured against the live library the first time this ran: `evidence-discipline`'s four
    assists entries were identical in content and in a different ORDER, and a plain `!=` called
    that stale. A detector whose first real report is noise is worse than no detector — it
    teaches its reader to skip the row. Each entry is a CANDIDATE a hook point evaluates by id,
    and nothing reads them positionally, so two orderings of the same four entries are the same
    declaration. Anything else (a scalar, a plain list, a mapping) is compared as written: an
    ordered list whose order DOES mean something must not be silently excused.
    """
    if isinstance(value, list) and value and all(
            isinstance(item, dict) and item.get("id") for item in value):
        return {str(item["id"]): {k: v for k, v in item.items() if k != "id"} for item in value}
    return value


def divergences(libraries_home: Path, *, seed_root: Path | None = None) -> list[dict]:
    """Every live doc whose engine-read declarations differ from its seed's.

    One row per (doc, key): `{"doc": "rules/evidence-discipline.md", "key": "assists",
    "kind": "stale"|"missing", "seed": <the seed's value>, "live": <the live one, absent when
    missing>}`. Rows are ordered by doc then key, so two boots of the same instance report the
    same list in the same order — a caller may fingerprint it.

    Nothing is written and nothing is parsed from the body. A doc the live library lacks is
    skipped: the file sync owns installing it, and a deletion must stick.
    """
    root = seed_root or (repo_root() / "library-seed")
    rows: list[dict] = []
    for kind, pattern in SEED_DOC_KINDS:
        keys = DECLARED_KEYS.get(kind)
        src = root / kind
        if not keys or not src.is_dir():
            continue                      # a kind with no engine-read declarations (workflows)
        for seed_file in sorted(src.glob(pattern)):
            live_file = libraries_home / kind / seed_file.name
            if not live_file.exists():
                continue
            seeded = _declarations(seed_file, keys)
            live = _declarations(live_file, keys)
            for key in keys:
                if key not in seeded:
                    continue              # `extra` is not reported — see the module docstring
                if key not in live:
                    rows.append({"doc": f"{kind}/{seed_file.name}", "key": key,
                                 "kind": MISSING, "seed": seeded[key]})
                elif _comparable(live[key]) != _comparable(seeded[key]):
                    rows.append({"doc": f"{kind}/{seed_file.name}", "key": key,
                                 "kind": STALE, "seed": seeded[key], "live": live[key]})
    return rows


def report(libraries_home: Path, *, routines_home: Path, seed_root: Path | None = None) -> int:
    """File ONE `seed_declarations_stale` row for this boot's divergences; return how many.

    Called at boot after the seed syncs (`cli_daemon`), so the number describes the library the
    daemon is actually about to serve. Read-only in every sense that matters: nothing is
    overwritten, no policy changes, and a failure here never reaches the boot — a detector that
    can fail a start is worse than the drift it reports.

    A stale declaration is a STANDING condition, not an incident: it is simply true until
    somebody changes a file, so the row is latched to one per instance per day
    (`health_cooldown.filed_within`). Without that latch the row would count daemon restarts —
    measured elsewhere on this stream at four copies of the same day's fact.
    """
    try:
        rows = divergences(libraries_home, seed_root=seed_root)
        if not rows:
            return 0
        if health_cooldown.filed_within(routines_home, EVENT, "", 24):
            return len(rows)
        from rsched.health.health_events import log_health_event

        log_health_event(routines_home, EVENT, routine="", run_id="", detail=detail(rows),
                         docs=len(rows), keys=sorted({str(row["key"]) for row in rows}))
        return len(rows)
    except Exception:            # pragma: no cover - a detector may never fail a boot
        log.warning("seed declaration check skipped", exc_info=True)
        return 0


def detail(rows: list[dict]) -> str:
    """The health row's one-line detail: how many, and which doc and key each one is about.

    Names every doc rather than a count alone — the count says a problem exists and the names
    say which declarations the engine is currently obeying against the seed's intent.
    """
    named = ", ".join(f"{row['doc']}:{row['key']} ({row['kind']})" for row in rows)
    one = len(rows) == 1
    return (f"{len(rows)} live library declaration{'' if one else 's'} "
            f"{'differs' if one else 'differ'} from the seed's: {named}")
