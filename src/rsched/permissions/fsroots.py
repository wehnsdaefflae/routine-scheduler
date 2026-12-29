"""What a FOLDER GRANT may be — an `fs_read_roots` / `fs_write_roots` entry, a conversation's
workdir, an `fs-*` entity — and the credential stores no grant may open.

The stores are the credential FILES in the instance's config dir, `~/.credentials`, `~/.ssh` and the
virtual machine's control directory:
a run holding one reads every routine's secrets and the operator's own token. A path is guarded
when it is a store, lies in one or CONTAINS one — so the config dir itself is refused, while a
sibling holding no credential (`config.yaml`) is clean. Every door a grant comes through asks
here, so no edge holds a weaker answer than another.
"""

from __future__ import annotations

import os
from pathlib import Path

from rsched.core import paths, rootresolve
from rsched.core.paths import expand

#: The credential entries of the instance config dir: the central secret store, the scoped
#: per-routine ones, the OAuth tokens, the push signing key and the per-machine ssh keys — and the
#: engine's own git settings, which decide what an unjailed git runs and where it pushes. Each
#: name belongs to the module that writes the file; `tests/permissions/test_guarded_roots.py` holds
#: this tuple equal to theirs, so a renamed store cannot become silently grantable.
CONFIG_DIR_CREDENTIALS = ("secrets.env", "secrets.d", "connections.json", "vapid-private.pem",
                          ".mounts", "git-views")
#: Credential stores outside the instance config dir. The last is the virtual machine's control
#: directory at its default place: its key lets the holder run commands as any routine there.
HOME_CREDENTIALS = ("~/.credentials", "~/.ssh", "~/.local/share/rsched-vm/machine")
#: The config-dir entries at the DEFAULT config location.
DEFAULT_CONFIG_CREDENTIALS = tuple(f"~/.config/routine-scheduler/{n}"
                                   for n in CONFIG_DIR_CREDENTIALS)
#: Moves the control directory (`rsched/sandbox/machine/client.py` reads it).
MACHINE_CONTROL_VAR = "MACHINE_CONTROL"
#: Guarded wherever this instance's config dir is: a routine.yaml may still name the default
#: location verbatim. Read at CALL time (`never_grantable_stores`).
NEVER_GRANTABLE = (*DEFAULT_CONFIG_CREDENTIALS, *HOME_CREDENTIALS)

#: Why a guarded root is refused, in the ONE wording every enforcer uses.
GUARDED_ROOT_REASON = (
    "is an instance credential store. The credential files in the config dir (secrets.env, "
    "secrets.d/, connections.json, the push key, .mounts/), ~/.credentials, "
    "~/.ssh and the virtual machine's control directory are never grantable to a routine by "
    "design: a run holding one reads every other routine's secrets and the operator's own token "
    "(docs/sandboxing.md). The config dir ITSELF is refused because it contains them — grant the "
    "specific file you need instead, such as "
    "config.yaml, which holds no credential")

#: The resolved guarded set, kept between calls as a one-entry `{key: spellings}`; the key is
#: the store list and each store's identity (`_store_identity`).
_GUARDED: dict[tuple, set[Path]] = {}


class RootGrantError(ValueError):
    """A folder-grant list the accept would refuse; `str()` is the sentence naming why."""


def never_grantable_stores() -> tuple[str, ...]:
    """Every path no grant may open: the credential entries of the config dir this instance
    actually LOADED (`RSCHED_CONFIG` may move it), the virtual machine's control directory where
    the environment puts it, plus `NEVER_GRANTABLE`.
    """
    base = paths.config_file().parent     # looked up per call: a test relocates the dir there
    moved = os.environ.get(MACHINE_CONTROL_VAR)
    return (*(str(base / name) for name in CONFIG_DIR_CREDENTIALS), *([moved] if moved else []),
            *NEVER_GRANTABLE)


def _spellings(path: str | Path) -> set[Path]:
    """The path as written (expanded) and as the kernel opens it (symlinks resolved): a grant
    is mounted by OPENING its root, which follows links. A loop or an unreadable component
    yields the written form alone — such a root cannot be opened, so it mounts nothing.
    """
    p = expand(path)
    try:
        return {p, p.resolve()}
    except (OSError, RuntimeError):
        return {p}


def _store_identity(stores: tuple[str, ...]) -> tuple:
    """What the resolved guarded set depends on, cheaply: one `lstat` per store. It changes
    the moment a store is created, replaced or re-pointed — exactly when a cached resolution
    would start lying — and `lstat` reads the final component as the link it may be while
    still traversing every directory above it.
    """
    out: list[object] = []
    for store in stores:
        try:
            st = expand(store).lstat()
        except OSError:
            out.append(None)
        else:
            out.append((st.st_dev, st.st_ino, st.st_mtime_ns))
    return tuple(out)


def _guarded_spellings() -> set[Path]:
    """Every spelling of every credential store, written and resolved. Resolving costs a
    `realpath` per store and the guard is asked once per root of every routine a scan reads,
    so the answer is cached while the stores' identity stands.
    """
    stores = never_grantable_stores()
    key = (stores, _store_identity(stores))
    cached = _GUARDED.get(key)
    if cached is None:
        cached = {g for store in stores for g in _spellings(store)}
        _GUARDED.clear()          # one entry only, so the cache cannot grow
        _GUARDED[key] = cached
    return cached


def touches_store(p: Path) -> bool:
    """Is `p`, exactly as given, a credential store, inside one, or a directory containing
    one? Resolves nothing: the caller picks the spellings.
    """
    return any(p == g or p in g.parents or g in p.parents for g in _guarded_spellings())


def store_inside(p: Path) -> Path | None:
    """The credential store `p` CONTAINS, or None — `p` itself and anything inside a store
    answer None, because those are the cases the one wording already describes.
    """
    return next((g for g in sorted(_guarded_spellings()) if p in g.parents), None)


def reason_for(root: str | Path) -> str:
    """Why THIS root is refused, in the wording its own case calls for.

    A path that IS a store, or lies in one, gets `GUARDED_ROOT_REASON`: it names the stores
    and what to grant instead. A path that merely CONTAINS one is a different mistake — a home
    directory is the common case — and that sentence misdescribes it twice over, calling the
    path a credential store and advising `config.yaml`, which is no advice for a home. So the
    containing case names the store that is inside and says to grant something narrower
    (F1102); the picker marks such a folder before the click.
    """
    for spelling in _spellings(root):
        if (store := store_inside(spelling)) is not None and not touches_store_directly(spelling):
            return (f"contains the credential store {store}, and a grant of it would mount that "
                    "store with it. Credential stores are never grantable to a routine by "
                    "design: a run holding one reads every other routine's secrets and the "
                    "operator's own token (docs/sandboxing.md). Grant a directory that holds no "
                    "credential store instead — one further in is usually the one you mean")
    return GUARDED_ROOT_REASON


def touches_store_directly(p: Path) -> bool:
    """Is `p` a credential store, or INSIDE one? The half of `touches_store` that is not the
    containing case — which `reason_for` must tell apart to word a refusal.

    `g in p.parents` is "p lies under the store"; `p in g.parents` would be the containing
    case and is the other half, which `store_inside` answers.
    """
    return any(p == g or g in p.parents for g in _guarded_spellings())


def never_grantable_fs(path: str | Path) -> bool:
    """True when the path reaches a credential store as written OR as resolved: a symlink to a
    store is the store.
    """
    return any(touches_store(p) for p in _spellings(path))


def reaches_store_only_through_a_link(path: str | Path) -> bool:
    """True when the path's WRITTEN form names no credential store but the path the kernel
    would open does — the jail assembler's question. A root naming a store openly is a config
    the loader reports and keeps; one reaching it through a link was approved as something else.
    """
    return not touches_store(expand(path)) and never_grantable_fs(path)


def guarded_roots(paths: object) -> list[str]:
    """The entries of a folder-grant list that reach a credential store, as written or as
    resolved — empty for a clean list. Takes the raw strings a routine.yaml or a PATCH carries.

    The whole list is resolved at once (`rootresolve.spellings_many`), because a root on a
    network mount costs a round trip and asking serially makes a config's roots additive.
    """
    if not isinstance(paths, (list, tuple)):
        return []
    entries = [p for p in paths if isinstance(p, (str, Path))]
    return [str(entry) for entry, spellings in rootresolve.spellings_many(entries).items()
            if any(touches_store(spelling) for spelling in spellings)]


def roots_naming_a_store(paths: object) -> list[str]:
    """The entries of a folder-grant list that name a credential store IN THE FILE's OWN TEXT —
    the config loader's question, which is advisory: it reports a store already in a
    routine.yaml and keeps the grant, so a root a routine runs on never vanishes under it.

    No filesystem resolution, so loading a config never waits on a network mount. The link
    case it cannot see is settled where it can be: as the jail is compiled.
    """
    if not isinstance(paths, (list, tuple)):
        return []
    return [str(entry) for entry in paths if isinstance(entry, (str, Path))
            and touches_store(expand(entry))]


def normalize_roots(key: str, values: object, *, current: list | None = None) -> list[str]:
    """One folder-grant list as it will be written, REPLACED wholesale: each entry stripped
    of whitespace and a trailing `/`, deduplicated, `~` kept. Pure, so the grant edges and the
    proposal judge share one answer. Raises `RootGrantError` naming a path that is not
    ABSOLUTE once `~`/`$VARS` expand (it would resolve against the daemon's working
    directory), or a credential store — unless `current`, what the routine already holds for
    this key, covers it; an edge MAKING a grant passes no `current`.
    """
    vals = values or []
    if not isinstance(vals, list) or any(not isinstance(p, str) or not p.strip() for p in vals):
        raise RootGrantError(f"{key}: must be a list of non-empty path strings")
    roots: list[str] = []
    for raw in vals:
        root = raw.strip().rstrip("/") or "/"
        if not is_absolute(root):
            raise RootGrantError(
                f"{key}: {raw!r} is not an absolute path (use /abs/path or ~/path)")
        if root not in roots:
            roots.append(root)
    if guarded := [g for g in guarded_roots(roots)
                   if not already_held_or_narrower(g, current)]:
        # Worded PER PATH: a root that CONTAINS a store is a different mistake from one that
        # is a store, and one sentence for both describes neither (F1102).
        raise RootGrantError("; ".join(f"{key}: {g} {reason_for(g)}" for g in guarded))
    return roots


def is_absolute(root: str) -> bool:
    """Is `root` absolute once `~` and `$VARS` expand? `~name` for an account that does not
    exist is not — it names nothing a run could reach.
    """
    try:
        return expand(root).is_absolute()
    except RuntimeError:
        return False


def already_held_or_narrower(value: str, current: list | None) -> bool:
    """Is `value` a root the routine ALREADY holds, or one strictly inside it? Either reaches
    nothing new, and narrowing a held store is what the loader's advisory asks for. A value
    containing a held root is a widening and is not covered; with no `current`, nothing is.
    Compared expanded, because a file may spell one path either way.
    """
    try:
        target = expand(value)
    except RuntimeError:
        return False
    for raw in current or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            held = expand(raw.strip().rstrip("/") or "/")
        except RuntimeError:
            continue
        if target == held or held in target.parents:
            return True
    return False
