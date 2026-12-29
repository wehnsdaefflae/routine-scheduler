"""Where the instance's files are, and the one way each kind is read and written.

Every cross-process file goes through `atomic_write`, so a reader sees the old file or the new
one, never a partial write; every append-only stream through `append_jsonl`, one `write(2)`
per call; every YAML file through `atomic_write_yaml` / `read_yaml`. Containment (`within`,
`resolve_rel`) is judged on RESOLVED paths, so neither `..` nor a symlink leaves a root.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import yaml

# ---- locations -----------------------------------------------------------------------------


def expand(p: str | Path) -> Path:
    """`p` with environment variables and `~` expanded."""
    return Path(os.path.expandvars(str(p))).expanduser()


def config_file() -> Path:
    """The server config: `$RSCHED_CONFIG`, else `~/.config/routine-scheduler/config.yaml`."""
    env = os.environ.get("RSCHED_CONFIG")
    if env:
        return expand(env)
    return expand("~/.config/routine-scheduler/config.yaml")


def repo_root() -> Path:
    """The source checkout's root — where deploy/, library-seed/ and util-seed/ live."""
    return Path(__file__).resolve().parents[3]


# ---- whole files ---------------------------------------------------------------------------


def atomic_write(path: str | Path, data: str | bytes, *, mode: int | None = None) -> Path:
    """Write via a tmp file and a rename in the target directory: a concurrent reader sees the
    old file or the new one, never a partial write.

    `mode` (permission bits, e.g. a prior `stat().st_mode`) is applied before the rename —
    pass it when overwriting, or the tmp file's 0600 drops the existing bits (notably +x).
    The DATA is fsynced before the rename; the directory deliberately is not: the guarantee is
    reader atomicity, not power-loss durability of the rename, and a lost directory entry
    leaves the prior valid file in place.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fmode, encoding = ("wb", None) if isinstance(data, bytes) else ("w", "utf-8")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, fmode, encoding=encoding) as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            Path(tmp).chmod(mode)
        Path(tmp).replace(path)
    except BaseException:
        try:
            Path(tmp).unlink()
        except OSError:
            pass
        raise
    return path


def atomic_write_json(path: str | Path, obj: object) -> Path:
    return atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def read_json(path: str | Path, default: object = None) -> object:
    """The parsed JSON file, or `default` when it is missing, unreadable or malformed.

    `UnicodeDecodeError` counts as malformed: a file whose bytes are not UTF-8 holds no JSON
    this system wrote, and a caller that has to catch it separately ends up re-implementing
    this function to do so. Every inline `json.loads(p.read_text())` is this, and several of
    them already caught it — so it belongs here, once.
    """
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return default


def atomic_write_yaml(path: str | Path, obj: object) -> Path:
    """Serialize `obj` as YAML and `atomic_write` it — the ONE writer of every YAML file this
    system owns, because the two dump options are a contract: `sort_keys=False` keeps the key
    order a person wrote in a file that is hand-edited, `allow_unicode=True` keeps a name
    readable instead of escaped.
    """
    return atomic_write(path, yaml.safe_dump(obj, sort_keys=False, allow_unicode=True))


def read_yaml(path: str | Path, default: object = None) -> Any:
    """Parse a YAML file, reading an EMPTY document as `default`.

    Unlike `read_json`, errors PROPAGATE (OSError, yaml.YAMLError). Nearly every YAML read is
    the first half of a read-modify-write of `routine.yaml`, and a default handed back for an
    unparseable file would rewrite a hand-broken config FROM that default, dropping every key
    that failed to parse. A reader that must turn a broken file into a problem string catches
    the two around this call.

    Parsed with libyaml (`CSafeLoader`), with no fallback: the same grammar an order of
    magnitude faster on the request path, and an environment without it should fail loudly.
    Returns `Any` because its callers index a mapping they then hand to pydantic.
    """
    return yaml.load(Path(path).read_text(encoding="utf-8"), Loader=yaml.CSafeLoader) or default


def ensure_gitignored(directory: Path, entry: str, why: str) -> None:
    """Keep `entry/` out of `directory`'s git repo: append it to the `.gitignore` there under
    a `# why` comment, once. The run-end autocommit is `git add -A`, so an engine-owned store
    inside a routine is ignored before the first thing lands in it. A line naming the entry,
    with or without its trailing slash, is enough.
    """
    gi = directory / ".gitignore"
    lines = gi.read_text(encoding="utf-8").splitlines() if gi.is_file() else []
    if any(ln.strip().rstrip("/") == entry for ln in lines):
        return
    atomic_write(gi, "\n".join([*lines, f"# {why}", f"{entry}/", ""]))


# ---- append-only streams -------------------------------------------------------------------


def append_jsonl(path: str | Path, *rows: object) -> None:
    """Append `rows` to the JSON-lines stream at `path` — the ONE writer of the system's
    append-only streams.

    The rows go out in ONE `write(2)` on an O_APPEND descriptor, the unit Linux appends whole:
    several processes append to every stream, and a buffered handle hands a long line to the
    kernel in pieces another writer's line can land between. Non-ASCII stays as written.
    Raises OSError like any write; a best-effort caller catches it.
    """
    data = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()
    if not data:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        view = memoryview(data)
        while view:                      # a regular file takes it whole; never assume it
            view = view[os.write(fd, view):]
    finally:
        os.close(fd)


def jsonl_records(text: str) -> list[dict]:
    """The JSON objects of a JSON-lines stream, in order — the ONE reader `append_jsonl` pairs
    with. A blank line, a torn tail, a line that does not parse and one that parses to
    something other than an object are skipped: a writer can die mid-line, and one bad row
    must never hide the rest. Splits on the newline byte alone — `str.splitlines` also breaks
    on U+2028, which a row may hold.
    """
    out: list[dict] = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def read_jsonl(path: str | Path) -> list[dict]:
    """`jsonl_records` of the file at `path`; a missing or unreadable file reads as empty.
    Decoded leniently: a writer that died inside a multi-byte character spoils only its own
    line.
    """
    try:
        return jsonl_records(Path(path).read_bytes().decode("utf-8", errors="replace"))
    except OSError:
        return []


# ---- containment and resolution ------------------------------------------------------------


def within(root: Path, candidate: Path) -> bool:
    """True if candidate (resolved) lies inside root (resolved)."""
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def directly_under(path: Path | str, home: Path | str | None) -> bool:
    """True when `path` is a directory DIRECTLY inside `home`, both resolved.

    How a run's KIND is told: a conversation, a detached background task and a scheduled
    routine differ by the HOME their directory sits in, never by the yaml's `kind:`. A missing
    home, or a path that cannot be resolved, is under nothing.
    """
    if home is None:
        return False
    try:
        return Path(path).resolve().parent == Path(home).resolve()
    except (OSError, RuntimeError):     # RuntimeError: a symlink loop
        return False


def _first_existing(base: Path, rel: Path, roots: Sequence[Path]) -> Path | None:
    """The first root that already holds `rel` — or, failing that, its parent directory — as
    the path under that root; None when neither is on disk anywhere.

    Two passes, in this order: a path that EXISTS names the file the action means; a path
    whose PARENT exists names where a new file's siblings already live, so a creating write
    lands where a read would, on evidence on disk. A traversal climbing out of the root it
    matched is not a hit. A root CONTAINING `base` is skipped: it is an ancestor, not an
    alternative, and `base` is the more specific place for that name.
    """
    base = base.resolve()
    roots = [r for r in roots if not within(r, base) or r.resolve() == base]
    for root in roots:
        candidate = root / rel
        if candidate.exists() and within(root, candidate):
            return candidate
    for root in roots:
        candidate = root / rel
        if candidate.parent.is_dir() and within(root, candidate):
            return candidate
    return None


def resolve_rel(base: Path, rel: str, extra_roots: Sequence[Path] = (), *,
                prefer_existing: bool = False) -> Path:
    """Resolve a path from an action: relative → under base, or under the allowed root that
    already holds it; absolute → must fall inside base or one of extra_roots. Raises
    PermissionError otherwise.

    `prefer_existing` is what the ACTION layer passes and no other caller does. With it a
    relative path is looked for in `[base, *extra_roots]` order — the first root holding the
    path, else the first holding its parent directory, else the plain `base` join — which is
    the action schema's promise of a path "relative to your working directory (or an allowed
    root)". Requiring the path or its directory to EXIST keeps the write side safe: a new file
    in a new directory still lands in the working directory.
    """
    p = expand(rel)
    roots = [base, *extra_roots]
    candidate = p if p.is_absolute() else (base / p)
    if prefer_existing and not p.is_absolute():
        candidate = _first_existing(base, p, roots) or candidate
    for root in roots:
        if within(root, candidate):
            return candidate.resolve()
    allowed = ", ".join(str(r) for r in roots)
    raise PermissionError(f"path {rel!r} is outside the allowed roots ({allowed})")


# ---- locks ---------------------------------------------------------------------------------


def repo_lock_path(home: Path) -> Path:
    """The commit-lock file for the git repo containing `home`, placed INSIDE the repository's
    git dir: every writer of one work tree agrees on one lock whichever subdir it names, and
    the lock is never a file an `add -A` sweeps into the tree. A linked worktree or a submodule
    has a `.git` FILE naming its git dir, and the lock goes there. A `.git` file naming nothing,
    or a tree with no repo at all, gets a dotfile at its root. The `git` util's runner keeps a
    copy of this rule (util-seed/utils/git, `_repo_lock`).
    """
    cur = Path(home).resolve()
    for d in (cur, *cur.parents):
        g = d / ".git"
        if g.is_dir():
            return g / "rsched-commit.lock"
        if g.is_file():
            named = _named_git_dir(g)
            return named / "rsched-commit.lock" if named else d / ".rsched-commit.lock"
    return cur / ".rsched-commit.lock"


def _named_git_dir(dot_git_file: Path) -> Path | None:
    """The git dir a `.git` FILE names (`gitdir: <path>`, relative to the file's own dir), or
    None when the file names none that exists.
    """
    try:
        text = dot_git_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    head, sep, target = text.strip().partition("gitdir:")
    if not sep or head.strip():
        return None
    named = (dot_git_file.parent / target.strip()).resolve()
    return named if named.is_dir() else None


@contextmanager
def file_lock(lock_path: str | Path, *, timeout: float = 30.0,
              poll: float = 0.05) -> Iterator[bool]:
    """Advisory exclusive lock across processes via `fcntl.flock`. Yields True once held, or
    False when `timeout` elapsed without acquiring: the caller then decides what it may still
    do unlocked, because a hung holder must never deadlock a writer. The lock file itself is
    never written.
    """
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    try:
        end = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= end:
                    break
                time.sleep(poll)
        yield acquired
    finally:
        if acquired:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
