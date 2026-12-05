"""First-boot bootstrap for a fresh deploy, and the top-ups every boot runs. There is no install
step, so the daemon's boot (rsched.cli_daemon) does it: generate a config with fresh
tokens if none exists (a fresh deploy must never serve an OPEN API), create the library repo
(utils_lib.ensure_library), then install every seed util and doc it lacks (`sync_seed_utils`,
`sync_seed_library_docs`) — add-only, which is also how a seed added later reaches an existing
instance.
"""
from __future__ import annotations

import logging
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import yaml

from . import libgit
from .paths import (
    atomic_write,
    config_file,
    repo_root,
)

log = logging.getLogger("rsched.bootstrap")


def ensure_config() -> bool:
    """Create config.yaml with random tokens if it's missing, and give an existing config a
    fresh `token` / `routine_token` wherever it holds none that is a SECRET: the key is
    absent, it carries a placeholder the repo publishes, or the routine token equals the
    primary (R94: the primary must never double as the routine tier, or the seal is vacuous).
    Returns True if it generated the whole config. Without this a fresh deploy has an empty
    token → auth is disabled → an open API on the LAN.

    The placeholder case is an old host install's: its install script copied the example and
    generated only the primary, so its routine tier answered to `change-me-too`; a config
    hand-copied from the example kept `change-me` as the console's own bearer. Both are values
    anyone who read the repo knows. An explicitly EMPTY value is left alone — for the routine
    tier that is the documented way to switch it off (config/server.py).
    """
    path = config_file()
    if path.exists():
        text = path.read_text(encoding="utf-8")
        stale = _tokens_to_replace(text)
        for key in stale:
            fresh = f'{key}: "{secrets.token_urlsafe(24)}"'
            text, n = re.subn(rf"(?m)^{key}:.*$", fresh, text, count=1)
            if not n:
                text = text.rstrip() + f"\n{fresh}\n"
        if stale:
            atomic_write(path, text)
            log.warning("boot: gave %s fresh %s — the old value was missing or a published "
                        "placeholder%s", path, " and ".join(stale),
                        " (read the new console token from the file)" if "token" in stale
                        else "")
        return False
    token = secrets.token_urlsafe(24)
    routine_token = secrets.token_urlsafe(24)
    example = _example_config()
    if example.exists():
        # replace WHATEVER token line the example carries (a drifted placeholder must
        # never ship as a known token / an empty token = an open API); none → append
        text, n = re.subn(r"(?m)^token:.*$", f'token: "{token}"',
                          example.read_text(encoding="utf-8"), count=1)
        if not n:
            text = text.rstrip() + f'\ntoken: "{token}"\n'
        text, n = re.subn(r"(?m)^routine_token:.*$", f'routine_token: "{routine_token}"',
                          text, count=1)
        if not n:
            text = text.rstrip() + f'\nroutine_token: "{routine_token}"\n'
    else:
        text = (f'bind: 127.0.0.1\nport: 8321\ntoken: "{token}"\n'
                f'routine_token: "{routine_token}"\n')
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, text)
    log.warning("first boot: generated %s with fresh access tokens", path)
    return True


def _example_config() -> Path:
    return repo_root() / "config" / "config.example.yaml"


#: The two bearer tokens a config carries, primary first.
TOKEN_KEYS = ("token", "routine_token")
#: Placeholders the repo has published for them. The example's CURRENT values are read from
#: the file as well, so a drifted placeholder is caught; these stay because configs written
#: from older examples still carry them.
PUBLISHED_PLACEHOLDERS = frozenset({"change-me", "change-me-too"})


def _tokens_to_replace(text: str) -> list[str]:
    """The TOKEN_KEYS this config needs a fresh secret for: absent, a published placeholder,
    or (the routine token) the same value as the primary. An explicitly empty value is a
    choice and stays. A config that does not parse is `load_server_config`'s to report, never
    this function's to rewrite.
    """
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError:
        return []
    if not isinstance(raw, dict):
        return []
    try:
        example = yaml.safe_load(_example_config().read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        example = {}
    known = PUBLISHED_PLACEHOLDERS | {str(example.get(k)) for k in TOKEN_KEYS
                                      if isinstance(example, dict) and example.get(k)}
    out = [k for k in TOKEN_KEYS
           if k not in raw or str(raw.get(k) or "") in known - {""}]
    routine = str(raw.get("routine_token") or "")
    if "routine_token" not in out and routine and routine == str(raw.get("token") or ""):
        out.append("routine_token")
    return out


# Historical data migrations are deliberately NOT kept in this module: each ran once on the
# production instance and was deleted after convergence — to convert a pre-0.8 backup, boot it
# on the matching older tag first.


#: The flat library doc kinds, with the glob that finds them — what `seed_libraries` lays down
#: and the boot sync tops up, ONE list so an install and a running instance cannot disagree
#: about what the library holds. `patterns` is here because a settings PATTERN is read LIVE —
#: by creation, the routine page and the recommender (docs/patterns.md) — so one that only ever
#: landed when the repo was first created would mean a pattern added to the seed later reaches
#: no existing instance at all. `reminders` carries only its README — the curated cautions
#: themselves are written by runs, under approval — but the DIRECTORY has to exist and be
#: tracked, or the store is invisible in the repo until the first write and the Library tab
#: has nothing to list.
SEED_DOC_KINDS = (("workflows", "*.py"), ("rules", "*.md"), ("permissions", "*.md"),
                  ("patterns", "*.yaml"), ("reminders", "*.md"))


def seed_libraries(home: Path) -> None:
    """Populate an empty library repo from the built-in seeds + git-init it, so an instance
    starts with the library whole: every SEED_DOC_KINDS kind, the playbooks/ subfolders and
    utils/. The `gu` dispatcher is installed by utils_lib.ensure_library on first use.
    """
    seed = repo_root() / "library-seed"
    home.mkdir(parents=True, exist_ok=True)
    for kind, pattern in SEED_DOC_KINDS:
        (home / kind).mkdir(exist_ok=True)
        for f in sorted((seed / kind).glob(pattern)):
            shutil.copy(f, home / kind / f.name)
    # playbooks are subfolders (MAIN.md + detail files) and utils are directories: whole trees
    for src, dest in ((seed / "playbooks", home / "playbooks"),
                      (repo_root() / "util-seed" / "utils", home / "utils")):
        dest.mkdir(exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
    if not (home / ".git").is_dir():
        libgit.init_repo(home, first_commit="seed library repo")
    else:
        # install-time seeding runs before any instance exists: no health stream to file in
        libgit.commit(home, "seed library repo", routines_home=None)
        libgit.install_push_hook(home)


def sync_seed_library_docs(libraries_home: Path, *, routines_home: Path) -> int:
    """Install seed workflows/rules/permissions/patterns MISSING from the live library (runs at
    every daemon boot, like sync_seed_utils). seed_libraries only runs at repo creation, so a
    pattern or rule added to library-seed/ later — e.g. the `converse` workflow the
    Conversations tab materializes — would never reach an existing instance. Copies each
    absent file verbatim; NEVER overwrites (local edits win). Returns how many landed.

    ADD-ONLY is not enough on its own: a doc the operator DELETED in the Library tab is also
    "missing", so without a guard every restart resurrected it — and pushed it, since the library
    repo has a post-commit push hook. `libgit.path_was_deleted` makes a deletion stick, exactly
    as `sync_seed_utils` has always done for utils. (`converse` is not at risk: it is refused at
    delete time by name, api_workflows.delete_workflow, rather than restored after the fact.)

    Content DRIFT is deliberately still not synced. These files are user-editable, so an
    overwrite would silently discard an operator's edit; a seed doc whose text must change on a
    live instance is converted by a one-shot migration instead (the CLAUDE.md rule).

    That is right for PROSE and insufficient for the frontmatter keys the ENGINE reads by name:
    a declaration is a contract with the engine rather than the operator's text, and this sync
    cannot carry one into a doc the live library already has. Two things answer that — the
    per-entry `assists:` sync (`rsched/seed_assists.py`), which carries what it can, and the
    read-only check that REPORTS what neither can (`rsched/seed_declarations.py`), so a stale
    declaration the engine is obeying against the seed's intent is a row rather than a silence.
    """
    root = repo_root() / "library-seed"
    installed: list[str] = []
    for kind, pattern in SEED_DOC_KINDS:
        src = root / kind
        dest = libraries_home / kind
        if not src.is_dir() or not libraries_home.is_dir():
            continue
        dest.mkdir(exist_ok=True)
        for f in sorted(src.glob(pattern)):
            rel = f"{kind}/{f.name}"
            if not (dest / f.name).exists() and not libgit.path_was_deleted(libraries_home, rel):
                shutil.copy(f, dest / f.name)
                installed.append(rel)
    # playbooks are subfolders (MAIN.md + detail files), not flat files — copy whole
    # subfolders missing from the live library (mirrors sync_seed_utils).
    pb_src, pb_dest = root / "playbooks", libraries_home / "playbooks"
    if pb_src.is_dir() and libraries_home.is_dir():
        pb_dest.mkdir(exist_ok=True)
        for d in sorted(p for p in pb_src.iterdir() if p.is_dir()):
            if not (pb_dest / d.name).exists() \
                    and not libgit.path_was_deleted(libraries_home, f"playbooks/{d.name}/MAIN.md"):
                shutil.copytree(d, pb_dest / d.name)
                installed.append(f"playbooks/{d.name}")
    if installed:
        log.warning("seed-sync: installed new library doc(s): %s", ", ".join(installed))
        libgit.commit(libraries_home,
                      f"seed-sync: install new library doc(s): {', '.join(installed)}",
                      routines_home=routines_home, paths=installed)
    return len(installed)


def adopt_library_edits(libraries_home: Path, *, routines_home: Path) -> bool:
    """Commit whatever OUT-OF-BAND edits the live library repo is carrying (runs at every
    daemon boot, after the seed syncs). Every managed write path commits what it writes
    (write_util / write_rule, the web save endpoints, seed-sync) — but a conversation
    editing library files through a filesystem grant, or the user in an editor, writes
    directly and nothing ever commits it: on 2026-08-13 the repo accumulated six loose
    rule/permission files across one working day (R332/R335), invisible to history — the
    one thing the repo exists to keep. Adopting the edits verbatim beats leaving them
    loose; the linter still reports nonconforming content on its own channel.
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


def sync_seed_utils(libraries_home: Path, *, routines_home: Path) -> int:
    """Install seed utils MISSING from the live util library (runs at every daemon boot).
    Bootstrap seeds utils only once, so a util added to util-seed/ after an instance was
    created never reached it — a permission could point at a util that doesn't exist
    (the reserved 'shell' util did exactly that). Copies each absent
    util-seed/utils/<name> verbatim; NEVER touches an existing util dir (local
    modifications stay untouched). Returns how many were installed.
    """
    src = repo_root() / "util-seed" / "utils"
    dest = libraries_home / "utils"
    if not src.is_dir() or not dest.is_dir():
        return 0   # no library yet — the daemon's boot creates it (ensure_library) before this
    from . import utils_lib

    installed = []
    for d in sorted(p for p in src.iterdir() if p.is_dir()):
        target = dest / d.name
        if target.exists():
            continue
        # Never resurrect a util the USER deleted (the library's git history knows) — the
        # same rule the engine enforces on write_util (authoring.recreate_denial). A missing
        # seed util with no deletion history is genuinely new and lands normally.
        if utils_lib.was_deleted(libraries_home, d.name):
            continue
        shutil.copytree(d, target)
        installed.append(d.name)
    if installed:
        log.warning("seed-sync: installed new seed util(s): %s", ", ".join(installed))
        libgit.commit(libraries_home,
                      f"seed-sync: install new seed util(s): {', '.join(installed)}",
                      routines_home=routines_home, paths=[f"utils/{n}" for n in installed])
    return len(installed)
