"""The directory picker behind the console's filesystem-root fields. Those fields are paths on the
SERVER, so the picker lists the daemon's filesystem, not the browser's: names and is-dir only,
never file contents, and never inside a credential store.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException

from rsched.core import paths
from rsched.permissions import fsroots
from rsched.permissions.fsroots import NEVER_GRANTABLE

router = APIRouter(tags=["fs"])

MAX_ENTRIES = 2000  # cap a pathologically large directory; the picker notes truncation


def _denied_roots() -> list[Path]:
    """The credential stores, whose very layout (key files, accounts, mount keys) is
    reconnaissance: every store no grant may open, the config dir this instance actually loaded,
    and `~/.claude`, which is off the never list only because the claude CLI needs it in the
    sandbox.
    """
    return [*(paths.expand(store) for store in NEVER_GRANTABLE), paths.config_file().parent,
            paths.expand("~/.claude")]


def _deny_sensitive(target: Path) -> None:
    """Refuse a credential store and everything under it."""
    for denied in _denied_roots():
        try:
            root = denied.resolve()
        except OSError:
            continue
        if target == root or root in target.parents:
            raise HTTPException(403, "that directory holds instance credentials — "
                                     "not browsable")


def _contains_a_store(target: Path) -> str:
    """The credential store `target` CONTAINS, "" when it holds none.

    The picker hides a store and what is under it (`_deny_sensitive`); a directory merely
    containing one stays browsable, because a home directory is the common case and hiding it
    would hide everything. But a GRANT refuses it too (`fsroots.touches_store` answers for a
    path that IS a store, is inside one, OR contains one), so the row says so here rather
    than letting the refusal arrive after the click (F1102).

    Asked of the GRANT itself (`fsroots.store_inside`), never re-derived here: this module's
    own denied list is wider — it also hides the config dir and `~/.claude` — and a row marked
    from it would claim a refusal that is not coming. Two readers of one question drifting
    apart is exactly what this defect was.
    """
    store = fsroots.store_inside(target)
    return str(store) if store is not None else ""


def _stat_entry(p: Path) -> tuple[bool, bool]:
    """(is_dir, unreadable) for one entry. One that cannot be stat'ed (a dead or forbidden mount)
    counts as an unreadable DIRECTORY, so the picker shows it and descending says what is wrong,
    where a plain file row would hide it.
    """
    try:
        return p.is_dir(), False
    except OSError:
        return True, True


@router.get("/fs/list")
def list_dir(path: str = "") -> dict:
    """The entries of `path` (default: the daemon user's home) as {path, parent, entries,
    truncated}: directories first, then files, each sorted case-insensitively. `parent` is null
    at the filesystem root; an entry that cannot be read is marked `unreadable`.

    A directory a folder grant would refuse for CONTAINING a credential store is browsable and
    carries `contains_store` — the store's path — so the picker can say so before the click
    instead of after it, both for the folder shown and for each listed subdirectory (F1102).
    """
    try:
        # RuntimeError: an unknown `~user`, or a symlink loop; ValueError: an embedded NUL
        target = Path(path.strip() or "~").expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(400, f"bad path: {exc}") from exc
    _deny_sensitive(target)
    # No `exists()` beforehand: it raises on a dead mount, and the listing says what is wrong.
    try:
        children = [(c, *_stat_entry(c)) for c in target.iterdir()]
    except FileNotFoundError as exc:
        raise HTTPException(404, f"no such directory: {target}") from exc
    except NotADirectoryError as exc:
        raise HTTPException(400, f"not a directory: {target}") from exc
    except PermissionError as exc:
        raise HTTPException(403, f"permission denied: {target}") from exc
    except OSError as exc:
        raise HTTPException(502, f"cannot list {target}: {exc.strerror or exc}") from exc
    children.sort(key=lambda t: (not t[1], t[0].name.lower()))
    entries = [{"name": c.name, "path": str(c), "is_dir": is_dir,
                **({"unreadable": True} if unreadable else {}),
                **({"contains_store": store} if is_dir and not unreadable
                   and (store := _contains_a_store(c)) else {})}
               for c, is_dir, unreadable in children[:MAX_ENTRIES]]
    parent = str(target.parent) if target.parent != target else None
    return {"path": str(target), "parent": parent, "entries": entries,
            "truncated": len(children) > MAX_ENTRIES,
            **({"contains_store": store} if (store := _contains_a_store(target)) else {})}
