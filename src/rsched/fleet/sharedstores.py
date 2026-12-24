"""SHARED STORES — directories several routines read and write together, and the NOTES channel
between the routines sharing one.

A shared store is a directory directly under `<routines_home>/.control/group-stores/`, and
nothing else records one: a routine SHARES a store when that directory is one of its own
`fs_write_roots`, so sharing cannot disagree with itself. A root ABOVE the stores shares none.
A NOTE is a file a sharer writes at `<store>/notes/<to-slug>/note-*.json`; the addressee's next
boot reads it once and deletes it — coordination, never tracked work, and it starts no run.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import yaml

from rsched.core import memo
from rsched.core.paths import expand, read_json, read_yaml

#: The directory every shared store sits in. FROZEN: routines address these paths in memory
#: they wrote themselves, so renaming it would mean editing agent-authored notes to keep them true.
STORES_DIRNAME = "group-stores"
NOTES_DIRNAME = "notes"
#: How many notes one boot shows. A note is a nudge, not a mailbox: past this the run is being
#: handed a backlog it will not read, and the oldest are the least likely to still matter.
MAX_NOTES_SHOWN = 20
#: How much of one note's text reaches the prompt.
TEXT_CAP = 2000


def stores_home(routines_home: Path) -> Path:
    return Path(routines_home) / ".control" / STORES_DIRNAME


def _resolved(path: object) -> Path | None:
    """`path` with `~`/`$VARS` expanded and symlinks resolved — the one form two spellings of the
    same directory compare equal in. None for a value that is not a path at all.
    """
    if not isinstance(path, (str, Path)) or not str(path).strip():
        return None
    try:
        return expand(path).resolve()
    except (OSError, RuntimeError):
        return None


def stores_of(routines_home: Path, fs_write_roots: Iterable[object]) -> list[Path]:
    """The shared stores among `fs_write_roots`, resolved, in the order the routine lists them:
    each root that IS a directory directly under the stores home. A root above it covers every
    store and shares none.
    """
    home = _resolved(stores_home(routines_home))
    out: list[Path] = []
    for root in fs_write_roots:
        p = _resolved(root)
        if p is not None and p.parent == home and p not in out:
            out.append(p)
    return out


def sharers(routines_home: Path, store: Path) -> list[str]:
    """Every routine slug whose OWN routine.yaml names `store` among its `fs_write_roots`, sorted.

    A scan of every routine.yaml in the home. One that cannot be read — caught mid-save — is a
    NON-sharer, never an exception: the harness contract, the state digest and the write gate
    all run through here.
    """
    target = _resolved(store)
    home = Path(routines_home)
    if target is None or not home.is_dir():
        return []
    return [rdir.name for rdir in sorted(home.iterdir())
            if not rdir.name.startswith(".") and (rdir / "routine.yaml").is_file()
            and target in _write_roots_of(rdir / "routine.yaml")]


def _write_roots_of(cfg: Path) -> list[Path]:
    """The resolved `fs_write_roots` one routine.yaml names — [] when it cannot be read.

    Memoized on the file's stat fingerprint, because every harness contract and every guarded
    note write scans the whole home.
    """
    def read() -> list[Path]:
        try:
            raw = read_yaml(cfg, {})
        except (OSError, yaml.YAMLError):        # a broken file shares nothing
            return []
        roots = raw.get("fs_write_roots") if isinstance(raw, dict) else None
        return [p for p in map(_resolved, roots if isinstance(roots, list) else [])
                if p is not None]

    return memo.memoized(f"write-roots:{cfg}", [cfg], read)


def notes_dir(store: Path, to_slug: str) -> Path:
    return Path(store) / NOTES_DIRNAME / to_slug


def drain(routines_home: Path, slug: str, fs_write_roots: Iterable[object]) -> list[dict]:
    """Every note waiting for `slug` in the stores it shares, oldest first, REMOVED as read.

    Delivered exactly once: a run that dies after boot loses its notes, because one that
    survived would be re-shown every run until someone deleted it by hand. The text is capped
    HERE because the read is the only half the engine owns — the writer is another routine's
    ordinary file write.
    """
    found: list[tuple[float, str, dict]] = []
    for store in stores_of(routines_home, fs_write_roots):
        d = notes_dir(store, slug)
        if not d.is_dir():
            continue
        for path in sorted(d.glob("note-*.json")):
            try:
                written = path.stat().st_mtime
            except OSError:
                continue
            rec = read_json(path)
            path.unlink(missing_ok=True)
            if isinstance(rec, dict) and str(rec.get("text") or "").strip():
                found.append((written, path.name, {
                    "from": str(rec.get("from") or "?"), "ts": str(rec.get("ts") or ""),
                    "text": str(rec["text"])[:TEXT_CAP]}))
    return [rec for _, _, rec in sorted(found, key=lambda row: (row[0], row[1]))]


def digest_section(notes: list[dict]) -> str:
    """The state-digest block for the notes boot drained — "" when there are none. Pure.

    Past the cap the NEWEST notes are shown and the run is told how many older ones were
    dropped, so the drop never reads as "that was all".
    """
    if not notes:
        return ""
    dropped = max(0, len(notes) - MAX_NOTES_SHOWN)
    lines = [f"- from {n['from']} ({n['ts']}): {n['text']}" for n in notes[dropped:]]
    tail = (f"\n({dropped} older note(s) were dropped unread — this channel is a nudge between "
            "routines sharing a store, not a mailbox.)" if dropped else "")
    return ("NOTES FROM ROUTINES YOU SHARE A STORE WITH (coordination — read once, now gone; "
            "they are NOT tracked anywhere and nobody is waiting on a reply):\n"
            + "\n".join(lines) + tail)


def contract_section(routines_home: Path, slug: str, fs_write_roots: Iterable[object]) -> str:
    """The SHARED STORES paragraph of the harness contract — "" when this routine shares none.

    Each store is listed with the OTHER routines sharing it: "leave a note for a sharer" is
    not actionable without their slugs.
    """
    stores = stores_of(routines_home, fs_write_roots)
    if not stores:
        return ""
    rows = []
    for store in stores:
        others = [s for s in sharers(routines_home, store) if s != slug]
        rows.append(f"- {store} — shared with "
                    + (", ".join(others) if others else "no other routine yet"))
    return ("\nSHARED STORES (read+write roots you share with other routines — exchange files "
            "with them there):\n" + "\n".join(rows)
            + "\nWrites are whole-file and last write wins per file, so prefer per-routine "
            "filenames (<your-slug>-<topic>.md) and treat shared files as read-mostly. To tell a "
            "routine sharing a store something, write a note for it: a JSON file "
            f'{{"from": "{slug}", "text": "…"}} at <store>/{NOTES_DIRNAME}/<their-slug>/'
            "note-<anything>.json. Their next run reads it once and it is gone — no approval, "
            "no tracking, nobody waiting on a reply — and only a routine sharing THAT store ever "
            "reads it. Use a note for coordination ('I staged X for you'); use `report` when "
            "someone must ACT on a problem and it has to be tracked until they answer — and to "
            "reach any routine that shares no store with you.")


def note_addressee(routines_home: Path, target: Path) -> tuple[Path, str] | None:
    """`(store, addressee)` when `target` lies inside `<store>/notes/<addressee>/`, else None."""
    home, path = _resolved(stores_home(routines_home)), _resolved(target)
    if home is None or path is None:
        return None
    try:
        parts = path.relative_to(home).parts
    except ValueError:
        return None
    if len(parts) < 3 or parts[1] != NOTES_DIRNAME:
        return None
    return home / parts[0], parts[2]


def note_refusal(routines_home: Path, target: Path) -> str | None:
    """Why a write creating `target` must not happen — None when it may.

    Only a path inside `<store>/notes/<x>/` is judged, and refused when `x` does not share
    that store: it reads notes only from the stores among its own write roots, so the note
    would sit unread while its writer believed it delivered. A sharer that starts no run
    would never read it either; that half needs the registry and is the caller's
    (`recipients.note_refusal`).
    """
    if (hit := note_addressee(routines_home, target)) is None:
        return None
    store, to = hit
    who = sharers(routines_home, store)
    if to in who:
        return None
    return (f"{to!r} does not share the store {store} — a routine reads notes only from the "
            "stores among its own read-write roots, so this note would never be read. Routines "
            f"sharing it: {', '.join(who) or 'none'}. To reach {to!r}, send an addressed "
            f"`report` with target {to!r} instead.")
