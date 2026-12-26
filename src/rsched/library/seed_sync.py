"""The seed trees' way into a live library, at every daemon boot: installing what it lacks, the
`assists:` entries its rules lack, and a commit for edits nobody committed.

Everything here is ADD-ONLY, because the live documents are the operator's to edit: a document
or an entry that is there is never changed, and one the library's git history shows was
removed is never brought back. A seed document whose PROSE must change on a live instance takes
a one-shot migration; a declaration no sync can carry is named by `seed_declarations.py`.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from rsched.core.frontmatter import parse_lenient
from rsched.core.paths import atomic_write, repo_root
from rsched.git import libgit
from rsched.utils import library as util_library

from .assists import performed_by

log = logging.getLogger(__name__)

#: The glob of the curated reminders. They are seeded into a store that holds none and never
#: topped up: a rule binds nobody until somebody holds it, but a universal reminder holds actions
#: in every routine at once, and what joins a store in use is approved there (`remind_confirm`).
CURATED = "*.json"

#: The library's flat document kinds with the glob that finds each — ONE list, so every reader
#: agrees about what a seeded library holds. `reminders` has two: its README and its entries.
SEED_DOC_KINDS = (("workflows", "*.py"), ("rules", "*.md"), ("permissions", "*.md"),
                  ("patterns", "*.yaml"), ("reminders", "*.md"), ("reminders", CURATED))


def sync_seed_library_docs(libraries_home: Path, *, routines_home: Path) -> int:
    """Install every seed document and playbook folder the live library lacks, verbatim, and
    commit them; the curated reminders only into a store that holds none. Returns how many landed.
    """
    root = repo_root() / "library-seed"
    if not libraries_home.is_dir():
        return 0
    installed: list[str] = []
    for kind, pattern in SEED_DOC_KINDS:
        src, dest = root / kind, libraries_home / kind
        if not src.is_dir():
            continue
        dest.mkdir(exist_ok=True)
        if pattern == CURATED and any(dest.glob(CURATED)):
            continue
        for f in sorted(src.glob(pattern)):
            rel = f"{kind}/{f.name}"
            if not (dest / f.name).exists() and not libgit.path_was_deleted(libraries_home, rel):
                shutil.copy(f, dest / f.name)
                installed.append(rel)
    playbooks, dest = root / "playbooks", libraries_home / "playbooks"
    if playbooks.is_dir():
        dest.mkdir(exist_ok=True)
        for d in sorted(p for p in playbooks.iterdir() if p.is_dir()):
            if not (dest / d.name).exists() \
                    and not libgit.path_was_deleted(libraries_home, f"playbooks/{d.name}/MAIN.md"):
                shutil.copytree(d, dest / d.name)
                installed.append(f"playbooks/{d.name}")
    if installed:
        log.warning("seed-sync: installed new library doc(s): %s", ", ".join(installed))
        libgit.commit(libraries_home,
                      f"seed-sync: install new library doc(s): {', '.join(installed)}",
                      routines_home=routines_home, paths=installed)
    return len(installed)


def sync_seed_utils(libraries_home: Path, *, routines_home: Path) -> int:
    """Install every seed util the live library lacks and commit them, so a permission never
    points at a util that does not exist. Returns how many landed; none before
    `ensure_library` has created the library.
    """
    src = repo_root() / "util-seed" / "utils"
    dest = libraries_home / "utils"
    if not src.is_dir() or not dest.is_dir():
        return 0
    installed = []
    for d in sorted(p for p in src.iterdir() if p.is_dir()):
        if (dest / d.name).exists() or util_library.was_deleted(libraries_home, d.name):
            continue
        shutil.copytree(d, dest / d.name)
        installed.append(d.name)
    if installed:
        log.warning("seed-sync: installed new seed util(s): %s", ", ".join(installed))
        libgit.commit(libraries_home,
                      f"seed-sync: install new seed util(s): {', '.join(installed)}",
                      routines_home=routines_home, paths=[f"utils/{n}" for n in installed])
    return len(installed)


def adopt_library_edits(libraries_home: Path, *, routines_home: Path) -> bool:
    """Commit whatever the live library carries uncommitted; True when a commit landed.

    Every managed write commits itself, but a conversation with a folder grant, or a person in
    an editor, writes directly, and the history is what the repo exists to keep. The content is
    taken verbatim; the linter reports what does not conform.
    """
    if not (libraries_home / ".git").is_dir():
        return False
    try:
        r = libgit.git(libraries_home, "status", "--porcelain")
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode != 0 or not r.stdout.strip():
        return False
    log.warning("boot: adopting out-of-band library edit(s):\n%s", r.stdout.strip())
    return libgit.commit(libraries_home, "boot: adopt out-of-band library edits",
                         routines_home=routines_home).status == "committed"


# --- rule assists, entry by entry ------------------------------------------------------------

def sync_seed_rule_assists(libraries_home: Path, *, routines_home: Path) -> list[str]:
    """Carry each `assists:` entry a live rule lacks over from its seed, and commit. Returns the
    changed files, relative to the library.

    An `assists:` block is not prose but the list of candidates a hook point evaluates, and a
    point with no candidates is indistinguishable from a dead one. Run after
    `sync_seed_library_docs`; a rule the live library does not have is that function's question.
    An entry that has the engine PERFORM an action is never carried: it would act in every routine
    already holding the rule, which is the operator's to confirm. `seed_declarations` names it.
    """
    library, seed_root = Path(libraries_home), repo_root() / "library-seed" / "rules"
    if not (library / "rules").is_dir() or not seed_root.is_dir():
        return []
    changed: list[str] = []
    for seed in sorted(seed_root.glob("*.md")):
        rel = f"rules/{seed.name}"
        if not (library / rel).exists():
            continue
        carried, why = _carry(library, rel, seed)
        if carried:
            changed.append(rel)
            log.warning("seed assists: carried %s into %s", ", ".join(carried), rel)
        elif why:
            log.info("seed assists: %s left alone — %s", rel, why)
    if changed:
        landed = libgit.commit(library, "rules: carry the seed `assists:` declarations the "
                                        "add-only file sync cannot (a hook point with no "
                                        "candidates is indistinguishable from a dead one)",
                               routines_home=routines_home, paths=changed)
        if landed.failed:       # changed on disk, not in the library's history: a person looks
            log.warning("seed assists: commit did not land: %s", landed.describe())
    return changed


def _carry(library: Path, rel: str, seed: Path) -> tuple[list[str], str]:
    """Insert the entries this live rule is missing. Returns (carried ids, why-not)."""
    live = library / rel
    try:
        live_text, seed_text = live.read_text(encoding="utf-8"), seed.read_text(encoding="utf-8")
    except OSError as exc:
        return [], f"not read: {exc}"
    live_meta, seed_meta = parse_lenient(live_text)[0], parse_lenient(seed_text)[0]
    if not live_meta or not seed_meta:
        return [], "frontmatter is not readable"
    seed_ids = _entry_ids(seed_meta)
    if not seed_ids:
        return [], "the seed declares none"
    held = set(_entry_ids(live_meta))
    missing = [name for name in seed_ids if name and name not in held]
    if not missing:
        return [], ""
    removed = _removed_ids(library, rel, missing)
    missing = [name for name in missing if name not in removed]
    acting = {a.id for a in performed_by(seed_meta.get("assists"), rule=live.stem)}
    withheld = [name for name in missing if name in acting]
    missing = [name for name in missing if name not in acting]
    if not missing:
        return [], (f"{', '.join(withheld)} would perform an action, which the operator adds"
                    if withheld else
                    "every missing declaration was removed from this rule deliberately")
    entries = _entry_lines(seed_text, missing)
    if not entries:
        return [], "the seed's entries could not be located"
    updated = _with_entries(live_text, entries)
    if updated is None:
        return [], "the live rule has neither an `assists:` block nor a `tags:` line"
    atomic_write(live, updated)
    return missing, ""


def _entry_ids(meta: dict) -> list[str]:
    """The ids a frontmatter's `assists:` block declares, in order."""
    block = meta.get("assists")
    if not isinstance(block, list):
        return []
    return [str(item.get("id") or "") for item in block if isinstance(item, dict)]


def _removed_ids(library: Path, rel: str, ids: list[str]) -> set[str]:
    """The missing ids this rule's git history once carried: somebody removed them.

    `git log -S` finds a commit that changed how often the text occurs, which for an id that is
    not there now means it was. A git failure reads as "not removed": the cost is one entry the
    operator deletes again, where the other reading would leave a hook point dead for good.
    """
    out: set[str] = set()
    for name in ids:
        try:
            r = libgit.git(library, "log", "--format=%h", "-S", f"id: {name}", "--", rel)
        except OSError:
            continue
        if r.returncode == 0 and r.stdout.strip():
            out.add(name)
    return out


def _in_block(line: str) -> bool:
    """Whether a frontmatter line still belongs to the block opened above it."""
    return line[:1] in (" ", "-", "\t")


def _entry_lines(seed_text: str, wanted: list[str]) -> str:
    """The seed's own LINES for the wanted ids, not a re-dump of the parsed YAML, so a folded
    scalar arrives as written and the diff stays readable.
    """
    lines = seed_text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.startswith("assists:")), len(lines))
    out: list[str] = []
    keep = False
    for line in lines[start + 1:]:
        if not _in_block(line):
            break
        if line.startswith("  - "):
            keep = any(f"id: {name}" in line for name in wanted)
        if keep:
            out.append(line)
    return "".join(out)


def _with_entries(live_text: str, entries: str) -> str | None:
    """The live rule with `entries` at the end of its `assists:` block, after the operator's own;
    a rule with no block gains one before `tags:`, where every seed rule carries it. None when
    it has neither.
    """
    at = live_text.find("\nassists:")
    if at >= 0:
        end = live_text.index("\n", at + 1) + 1
        for line in live_text[end:].splitlines(keepends=True):
            if not _in_block(line):
                break
            end += len(line)
        return live_text[:end] + entries + live_text[end:]
    head, marker, rest = live_text.partition("\ntags:")
    return f"{head}\nassists:\n{entries.rstrip()}{marker}{rest}" if marker else None
