# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""git — clone, log, restore, sync, inspect, tag, fast-forward, prune branches, manage a worktree, reword a commit or replay commits in a git repository (verb-dispatched; routines have no shell).

usage: gu git <clone|log|restore|sync|inspect|tag|fast-forward|branches|worktree|reword|apply-commits> …
  git clone URL TARGET_DIR [--depth N] [--json]
  git log <repo> [--since <ref>] [--max <n>] [--path <pathspec>] [--json]
           (aliases: --repo <repo>, --since-commit <ref>, --limit <n>, --file <pathspec>)
  git restore REPO_PATH [FILE ...] [--json]
  git sync REPO_PATH [-m MESSAGE] [--no-push] [--no-pull] [--on-conflict abort|hold]
           [--continue] [--abort-rebase] [--json]
           --on-conflict hold leaves a conflicted rebase in progress and names its files; edit
           each to its final content, then --continue (refused while conflict markers remain)
  git inspect REPO [--path PATH] [--json]
           read-only HEAD + short status + full `diff HEAD` + untracked list
  git tag REPO [NAME] [--at REF] [-m MSG] [--push] [--force] [--json]
           annotated tag at --at (default HEAD), idempotent; no NAME lists the tags
  git fast-forward REPO --to REF [--expect SHA] [--fetch] [--json]
           CLEAN checkout only; fetch optionally, refuse divergent history, never commit/rebase
           --expect SHA takes a full or ABBREVIATED object name (7+ hex), never a symbolic ref;
           the same holds for reword and apply-commits below
  git branches REPO [--remote origin] [--base main] [--prune-shipped] [--json]
           fetch and inventory remote heads; prune only patch-equivalent shipped branches
  git worktree REPO list|add|remove [PATH] [--branch NAME] [--at REF] [--json]
           a relative PATH is resolved against REPO, as `git -C REPO` does, not the caller's cwd
           add creates branch NAME at --at, or attaches an existing one at its own tip;
           remove refuses dirty or untracked work
           remove --branch NAME also deletes that local branch only if it has no unshipped work
  git reword REPO --expect SHA --message TEXT [--base-ref origin/main] [--json]
           reword an unshipped tip; preserve author, tree and pending edits; never push
  git apply-commits REPO --commit REF [--commit REF ...] --expect SHA [--json]
           CLEAN checkout only; replay without committing for gating; conflict restores HEAD
  git selftest   (same as: git --selftest)
tags: git, dev, history, code, sync
calls: (none)
net: outbound
fs: roots, ro ~/.config/gh
secrets: (none)

Every verb is one function returning a result dict, and `main` alone reports it: JSON, or a
verb's own text without --json (inspect and the verbs after tag print JSON either way). Exit 0
when the result is not `ok: false`, 1 when it is or when the call raised (`error: …` on stderr),
2 for a bad call.

Every git command goes through ONE runner, `_git`: a call that outlives its timeout, or this
util being ended, is TERMINATED with its hooks, because git deletes the `index.lock` it holds
in its SIGTERM handler and nowhere else. A caller-supplied URL or revision is passed after `--`
or `--end-of-options`, or refused when it starts with `-`, so git never reads it as an option.
--selftest is an offline pass over the main verbs in a throwaway repository.
"""

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

#: What a call naming no verb prints: the docstring's own usage block, so the two cannot drift.
USAGE = __doc__[__doc__.index("usage:"):__doc__.index("\ntags:")]

#: One git call's deadline, unless the call names its own. `log` and `inspect` only read and
#: keep none: they live within the deadline of the util call.
GIT_TIMEOUT_S = 60
CLONE_TIMEOUT_S = 300
#: The deadline where a call's work is bound by the repository's size or by the network. It
#: exists to stop a genuine hang, so it sits well above the slowest legitimate staging.
SYNC_TIMEOUT_S = 900
#: Between SIGTERM and SIGKILL for a git call being ended: the scheduler's own grace
#: (`rsched.core.procgroup.TERM_GRACE_S`), which a uv script cannot import. A git blocked in
#: stalled I/O runs its handler only once the I/O returns.
TERM_GRACE_S = 30
#: The process groups of the git calls in flight: whom a SIGTERM to this util is handed on to.
_IN_FLIGHT: set[int] = set()

#: The identity a commit is made under when the repository's configuration names none, without
#: which git refuses to commit at all. Never imposed on a repository that has one.
FALLBACK_IDENTITY = ("-c", "user.name=routine-scheduler",
                     "-c", "user.email=noreply@routine-scheduler.local")
#: `rebase --continue` opens an editor on the replayed commit's message; `true` accepts it.
NO_EDITOR = ("-c", "core.editor=true")


class BadCallError(ValueError):
    """The arguments parsed but do not make a call: exit 2, not 1."""


class GitError(RuntimeError):
    """A git command failed; the message is git's own words."""


# ------------------------------------------------------------------------- running git ---

def _end_group(proc: "subprocess.Popen[str]") -> None:
    """End the process group `proc` leads the way `rsched.core.procgroup.terminate` does:
    SIGTERM to every member, up to TERM_GRACE_S for ALL of them to exit (a hook's children
    too), SIGKILL for whatever is left. The leader is reaped either way."""
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    deadline = time.monotonic() + TERM_GRACE_S
    while True:
        proc.poll()                    # reap the leader first: its zombie answers for the group
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return
        if time.monotonic() >= deadline:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return
        time.sleep(0.05)


def _hand_on_sigterm(signum: int, _frame: FrameType | None) -> None:
    """The scheduler ends this util by SIGTERM to the util's process group, which a git call's
    own group does not share. Pass it on and leave: `_git` waits for the group on the way out."""
    for pgid in list(_IN_FLIGHT):
        with suppress(ProcessLookupError):
            os.killpg(pgid, signal.SIGTERM)
    raise SystemExit(128 + signum)


def _git(repo: Path | str | None, *args: str, timeout: float | None = GIT_TIMEOUT_S,
         errors: str = "strict") -> "subprocess.CompletedProcess[str]":
    """Run `git -C repo ARGS` (no `-C` when `repo` is None) and return it, whatever it exited.

    Git leads a process group of its own, so ending it reaches the hook it waits on and that
    hook's children. A call that outlives `timeout` raises subprocess.TimeoutExpired once the
    group has stopped. `GIT_OPTIONAL_LOCKS=0` keeps a read from taking the index lock, and
    `core.quotePath=false` reports a path as the file's own name, since callers act on it.
    `errors` is the decoding of what git prints.
    """
    cmd = ["git", "-c", "core.quotePath=false",
           *(["-C", str(repo)] if repo is not None else []), *args]
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, errors=errors,
                          start_new_session=True,
                          env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"}) as proc:
        _IN_FLIGHT.add(proc.pid)
        try:
            out, err = proc.communicate(timeout=timeout)
        except BaseException:          # its own timeout, or this util being ended
            _end_group(proc)
            raise
        finally:
            _IN_FLIGHT.discard(proc.pid)
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _sync_git(repo: Path, *args: str) -> "subprocess.CompletedProcess[str]":
    """`_git` at the size- and network-bound deadline."""
    return _git(repo, *args, timeout=SYNC_TIMEOUT_S)


def _said(done: "subprocess.CompletedProcess[str]", limit: int | None = 300) -> str:
    """Git's own words about a failed call."""
    return (done.stderr or done.stdout).strip()[:limit]


def _out(repo: Path | str | None, *args: str, timeout: float | None = GIT_TIMEOUT_S) -> str:
    """The stdout of a git call that has to succeed; GitError with git's words when it fails."""
    done = _git(repo, *args, timeout=timeout)
    if done.returncode != 0:
        raise GitError(_said(done, None) or f"git exited {done.returncode}")
    return done.stdout


# ------------------------------------------------------------- what a repository is asked ---

def _work_tree(repo_path: str) -> Path:
    """`repo_path` as the top of a git work tree, or ValueError. Its `.git` is the repository
    directory or, in a linked worktree or a submodule, a FILE naming it."""
    repo = Path(repo_path).expanduser()
    if not (repo / ".git").exists():
        raise ValueError(f"{repo} is not a git repository")
    return repo


def _commit_sha(repo: Path, ref: str) -> str:
    """The full sha of the commit `ref` names, "" when it names none."""
    found = _sync_git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options",
                      f"{ref}^{{commit}}")
    return found.stdout.strip() if found.returncode == 0 else ""


def _has_remote(repo: Path) -> bool:
    return bool(_sync_git(repo, "remote").stdout.strip())


def _is_clean(repo: Path) -> bool:
    """No staged, unstaged or untracked change. A `status` that fails is not clean."""
    status = _sync_git(repo, "status", "--porcelain", "--untracked-files=all")
    return status.returncode == 0 and not status.stdout.strip()


def _has_unshipped(repo: Path, base: str, tip: str) -> bool:
    return _count_unshipped(repo, base, tip) > 0


def _count_unshipped(repo: Path, base: str, tip: str) -> int:
    """How many commits on `tip` have no patch-equivalent commit on `base`."""
    return sum(line.startswith("+") for line in _out(repo, "cherry", base, tip).splitlines())


def _identity_for(repo: Path) -> tuple[str, ...]:
    """`-c` overrides for every git call that writes a commit (a rebase rewrites committers
    too); empty when the repo, global or system configuration names an author."""
    try:
        named = all(_git(repo, "config", "--get", key).stdout.strip()
                    for key in ("user.name", "user.email"))
    except (OSError, ValueError, subprocess.SubprocessError):
        named = False
    return () if named else FALLBACK_IDENTITY


def _expect_mismatch(repo: Path, head: str, expect: str) -> str:
    """"" when `expect` names the commit at `head`; else the refusal to report.

    --expect is a compare-and-swap guard, so only a hex object name of 7 characters or more is
    resolved: a symbolic ref such as the current branch would be trivially true. An ambiguous
    abbreviation resolves to nothing and is refused.
    """
    if expect == head:
        return ""
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", expect) and _commit_sha(repo, expect) == head:
        return ""
    return f"HEAD changed: expected {expect}, found {head}"


# ------------------------------------------------------------------- the per-repo lock ---

def _named_git_dir(dot_git_file: Path) -> Path | None:
    """The git dir a `.git` FILE names (`gitdir: <path>`, relative to the file's own dir), or
    None when it names none that exists (a copy of `rsched.core.paths._named_git_dir`)."""
    try:
        text = dot_git_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    head, sep, target = text.strip().partition("gitdir:")
    if not sep or head.strip():
        return None
    named = (dot_git_file.parent / target.strip()).resolve()
    return named if named.is_dir() else None


def _lock_path(repo: Path) -> Path:
    """The commit lock the engine takes for this repo too (`rsched.core.paths.repo_lock_path`):
    in the git dir, never in a work tree whose `add -A` would stage it."""
    git_dir: Path | None = repo / ".git"
    if git_dir is not None and git_dir.is_file():
        git_dir = _named_git_dir(git_dir)
    if git_dir is not None and git_dir.is_dir():
        return git_dir / "rsched-commit.lock"
    return repo / ".rsched-commit.lock"


@contextmanager
def _repo_lock(repo: Path, timeout: float = 30.0) -> Iterator[None]:
    """Take turns with the engine's own commits in this repo. Best-effort: it proceeds after
    `timeout`, so a hung holder never deadlocks a sync."""
    try:
        fd = os.open(str(_lock_path(repo)), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield
        return
    end = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    break
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)                   # closing the descriptor releases the lock


# ------------------------------------------------------------------------------- clone ---

def clone(url: str, target: str, depth: int = 0) -> dict:
    target_path = Path(target).expanduser()
    if target_path.exists() and any(target_path.iterdir()):
        raise ValueError(f"target directory exists and is not empty: {target_path}")
    target_path.mkdir(parents=True, exist_ok=True)
    done = _git(None, "clone", "--quiet", *(["--depth", str(depth)] if depth else []),
                "--", url, str(target_path), timeout=CLONE_TIMEOUT_S)
    if done.returncode != 0:
        raise GitError(_said(done, 500))
    head = _git(target_path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    files = _git(target_path, "ls-files", "-z").stdout.split("\0")
    return {"url": url, "target": str(target_path), "branch": head or "HEAD",
            "files": len([f for f in files if f]), "ok": True}


# --------------------------------------------------------------------------------- log ---

_COMMIT_MARK = "@@COMMIT@@"


def log(repo: str, since: str | None = None, max_n: int = 20,
        paths: list[str] | None = None) -> dict:
    """The commits after `since`, or the newest `max_n`, each with its per-file line counts,
    and the 15 files that churned most across them."""
    done = _git(repo, "log", "--numstat", "--date=short",
                f"--pretty=format:{_COMMIT_MARK}%H%x1f%an%x1f%ad%x1f%s",
                *([] if since else [f"-n{max_n}"]), "--end-of-options",
                *([f"{since}..HEAD"] if since else []), *(["--", *paths] if paths else []),
                timeout=None)
    if done.returncode != 0:
        raise GitError(done.stderr.strip() or "git log failed")
    commits: list[dict] = []
    churn: dict[str, int] = {}
    for line in done.stdout.splitlines():
        if line.startswith(_COMMIT_MARK):
            sha, author, date, subject = line[len(_COMMIT_MARK):].split("\x1f", 3)
            commits.append({"hash": sha, "short": sha[:10], "author": author, "date": date,
                            "subject": subject, "files": [], "added": 0, "removed": 0})
            continue
        counts = line.split("\t")
        if not commits or len(counts) != 3:
            continue
        added, removed = (int(n) if n.isdigit() else 0 for n in counts[:2])   # "-" for a binary
        path = counts[2]
        commits[-1]["files"].append({"add": added, "rem": removed, "path": path})
        commits[-1]["added"] += added
        commits[-1]["removed"] += removed
        churn[path] = churn.get(path, 0) + added + removed
    hot = sorted(churn.items(), key=lambda kv: kv[1], reverse=True)[:15]
    return {"repo": repo, "since": since, "paths": paths or None, "count": len(commits),
            "commits": commits, "hotspots": [{"path": p, "churn": c} for p, c in hot]}


def _log_text(result: dict, _args: argparse.Namespace) -> str:
    lines = [f"repo: {result['repo']}  commits: {result['count']}  since: {result['since']}"
             + (f"  paths: {result['paths']}" if result["paths"] else "")]
    for c in result["commits"]:
        lines += [f"\n{c['short']} {c['date']} {c['author']}: {c['subject']}",
                  f"  +{c['added']} -{c['removed']} across {len(c['files'])} files"]
        lines += [f"    +{f['add']} -{f['rem']} {f['path']}" for f in c["files"]]
    lines.append("\nchurn hot-spots:")
    lines += [f"  {h['churn']:6d}  {h['path']}" for h in result["hotspots"]]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- restore ---

def _within(root: Path, path: Path) -> bool:
    """Whether `path` itself LIVES under `root`. Only its directory is resolved: a symlink
    inside the repo is the repo's to delete (the link, never its target), while `..` or a
    symlinked directory leading out of the repo is not."""
    return (path.parent.resolve() / path.name).is_relative_to(root.resolve())


def restore(repo_path: str, files: list[str] | None = None) -> dict:
    """Return the repo, or the named FILES, to HEAD, in the index AND the working tree.

    A NAMED path that HEAD lacks is removed: a staged addition from the index and the disk, an
    untracked file from the disk, never one outside the repo or inside its `.git`. With no
    FILE, every path HEAD has is restored and nothing else is touched. Every refusal is
    reported under `errors`, and `ok` is False then.
    """
    repo = _work_tree(repo_path)
    if _git(repo, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        raise ValueError(f"{repo} has no commit yet — there is no HEAD to restore to")
    to_head = ("restore", "--source=HEAD", "--staged", "--worktree")
    restored: list[str] = []
    removed: list[str] = []
    errors: list[dict] = []
    for name in files or []:
        path = repo / name
        # Known = in the index or in HEAD (a staged deletion is still HEAD's to bring back).
        if _git(repo, "ls-files", "--error-unmatch", "--with-tree=HEAD", "--",
                name).returncode == 0:
            done = _git(repo, *to_head, "--", name)
            if done.returncode != 0:
                errors.append({"path": name, "error": _said(done)})
            else:
                (restored if os.path.lexists(path) else removed).append(name)
        elif not os.path.lexists(path):
            continue
        elif not _within(repo, path) or _within(repo / ".git", path):
            errors.append({"path": name,
                           "error": "outside the repository's working tree — not deleted"})
        elif path.is_dir() and not path.is_symlink():
            errors.append({"path": name,
                           "error": "an untracked directory — name the files to delete"})
        else:
            path.unlink()
            removed.append(name)
    if not files:
        done = _git(repo, *to_head, "--overlay", "--", ".")   # removes nothing HEAD lacks
        if done.returncode != 0:
            errors.append({"path": ".", "error": _said(done)})
        else:
            restored.append(".")
    return {"repo": str(repo), "restored": restored, "removed": removed, "ok": not errors,
            **({"errors": errors} if errors else {})}


# -------------------------------------------------------------------------------- sync ---

#: A line git writes around the two sides of a conflict.
_MARKER_RE = re.compile(r"(?:<{7,}|\|{7,}|>{7,})(?: .*)?|={7}")


def _unmerged(repo: Path) -> dict[str, set[int]]:
    """Every unmerged path with the index stages it has (1 base, 2 ours, 3 theirs). Read from
    the index, never from git's prose, and NUL-separated, so a path is the file's own name."""
    stages: dict[str, set[int]] = {}
    for entry in _sync_git(repo, "ls-files", "-u", "-z").stdout.split("\0"):
        meta, _, path = entry.partition("\t")          # "<mode> <sha> <stage>\t<path>"
        if path:
            stages.setdefault(path, set()).add(int(meta.split()[2]))
    return stages


def _conflict(path: str, stages: set[int]) -> dict:
    """The conflict as a caller is told it. A missing base (both sides created the path) and a
    missing side (one deleted what the other changed) have no derivable answer."""
    kind = ("add-add" if 1 not in stages else
            "both-modified" if {2, 3} <= stages else "modify-delete")
    return {"path": path, "kind": kind}


def _conflicts(repo: Path) -> list[dict]:
    return [_conflict(path, stages) for path, stages in sorted(_unmerged(repo).items())]


def _marker_lines(repo: Path, path: str, stages: set[int]) -> list[int]:
    """The line numbers of the conflict markers left in an unmerged file. A marker-shaped line
    that one of the merged versions already holds is content, not a leftover."""
    file = repo / path
    if file.is_symlink() or not file.is_file():
        return []
    found = [(n, line) for n, line in
             enumerate(_marker_shaped(file.read_text(encoding="utf-8", errors="replace")), 1)
             if line]
    if not found:
        return []
    content = {line for stage in stages for line in _marker_shaped(
        _git(repo, "cat-file", "blob", f":{stage}:{path}", errors="replace").stdout)}
    return [n for n, line in found if line not in content]


def _marker_shaped(text: str) -> list[str]:
    """Each line of `text`, blanked unless it has the shape of a conflict marker."""
    lines = (line.rstrip("\r") for line in text.split("\n"))
    return [line if _MARKER_RE.fullmatch(line) else "" for line in lines]


def _stage_all(repo: Path) -> dict:
    """`git add -A`; {} when it staged, else the fields of the refusal.

    `add -A` marks every unmerged path resolved whatever it holds, and a commit or a
    `rebase --continue` then records it. So nothing is staged while an unmerged file still
    holds git's conflict markers. A failed staging is named here: the commit after it would
    only say that nothing was staged.
    """
    # `add -A` stages the whole tree from any directory in it, so the whole tree is read.
    top = Path(_sync_git(repo, "rev-parse", "--show-toplevel").stdout.removesuffix("\n") or repo)
    unmerged = _unmerged(top)
    marked = {path: lines for path in sorted(unmerged)
              if (lines := _marker_lines(top, path, unmerged[path]))}
    if marked:
        where = "; ".join(f"{path} (line {', '.join(map(str, lines[:6]))})"
                          for path, lines in list(marked.items())[:5])
        more = f" and {len(marked) - 5} more" if len(marked) > 5 else ""
        return {"rebase_in_progress": _rebase_in_progress(repo),
                "conflicts": [_conflict(path, unmerged[path]) for path in marked],
                "error": f"conflict markers are still in {where}{more} — edit each file to its "
                         "final content and call again; nothing was staged"}
    done = _sync_git(repo, "add", "-A")
    if done.returncode == 0:
        return {}
    why = _said(done) or f"git add -A failed with exit {done.returncode} and printed nothing"
    return {"stage_failed": True, "error": "git add -A failed: " + why}


def _rebase_in_progress(repo: Path) -> bool:
    git_dir = repo / (_sync_git(repo, "rev-parse", "--git-dir").stdout.strip() or ".git")
    return (git_dir / "rebase-merge").exists() or (git_dir / "rebase-apply").exists()


def _rescue_tag(repo: Path, branch: str) -> str:
    """Tag the REMOTE tip before a rebase rewrites local history on top of it, so a resolution
    that drops one of the remote's changes leaves its commit reachable. "" without a tip."""
    remote_tip = _commit_sha(repo, f"origin/{branch}")
    if not remote_tip:
        return ""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    tag_name = f"git-sync-pre-rebase/{branch}/{stamp}"
    _sync_git(repo, "tag", "-f", tag_name, remote_tip)
    return tag_name


def _push(repo: Path, ref: str) -> dict:
    """Push `ref` to origin: {"pushed"}, with `push_error` when the remote or git refused."""
    done = _sync_git(repo, "push", "origin", ref)
    if done.returncode == 0:
        return {"pushed": True}
    return {"pushed": False, "push_error": _said(done)}


def _commit_staged(repo: Path, message: str, identity: tuple[str, ...]) -> dict:
    """Commit the index: {"committed", "had_changes"}, with `commit_error` when a commit was
    owed and refused. That text is never empty (a hook may refuse in silence), so its
    presence IS the refusal."""
    if not _sync_git(repo, "status", "--porcelain").stdout.strip():
        return {"committed": False, "had_changes": False}
    done = _sync_git(repo, *identity, "commit", "-qm", message or "sync")
    if done.returncode == 0:
        return {"committed": True, "had_changes": True}
    return {"committed": False, "had_changes": True,
            "commit_error": _said(done, 500) or (
                f"git commit was refused (exit {done.returncode}) with no message on stdout or "
                "stderr — likely a hook that exits non-zero silently")}


def _pull(repo: Path, branch: str, identity: tuple[str, ...], hold: bool) -> dict:
    """Rebase local work onto origin: {"pulled", "pull_attempted"}, with `pull_error` when it
    failed. A conflict is aborted, or with `hold` left in progress and reported."""
    _sync_git(repo, "fetch", "--quiet", "origin", branch)
    rescue = _rescue_tag(repo, branch)
    done = _sync_git(repo, *identity, "pull", "--rebase", "--quiet", "origin", branch)
    if done.returncode == 0:
        return {"pulled": True, "pull_attempted": True}
    failed = {"pulled": False, "pull_attempted": True, "pull_error": _said(done)}
    if hold and _rebase_in_progress(repo):
        return {**failed, "rebase_in_progress": True, "conflicts": _conflicts(repo),
                "rescue_tag": rescue}
    _sync_git(repo, "rebase", "--abort")
    return failed


def sync(repo_path: str, message: str = "", push: bool = True, pull: bool = True,
         on_conflict: str = "abort") -> dict:
    """Commit local changes, pull --rebase from origin, push. `ok` is True when every step
    that was attempted succeeded; a skipped step is not a failure.

    Nothing is pushed while a rebase is held (HEAD is mid-replay) or after a refused commit
    (the remote would move while the caller's work sits uncommitted).
    """
    repo = _work_tree(repo_path)
    identity = _identity_for(repo)
    with _repo_lock(repo):             # every step that touches the index, never the push
        refusal = _stage_all(repo)
        if refusal:
            return {"repo": str(repo), "ok": False, "committed": False, **refusal}
        committed = _commit_staged(repo, message, identity)
        has_remote = _has_remote(repo)
        branch = _sync_git(repo, "symbolic-ref", "--short", "HEAD").stdout.strip() or "main"
        pulled = {"pulled": False, "pull_attempted": False}
        if pull and has_remote:
            pulled = _pull(repo, branch, identity, hold=on_conflict == "hold")
    pushed = {"pushed": False, "push_attempted": False}
    if (push and has_remote and "commit_error" not in committed
            and not pulled.get("rebase_in_progress")):
        pushed = {**_push(repo, branch), "push_attempted": True}
    result = {"repo": str(repo), **committed, **pulled, **pushed}
    result["ok"] = not any(key in result for key in ("commit_error", "pull_error", "push_error"))
    return result


def continue_rebase(repo_path: str, push: bool = True) -> dict:
    """Stage what the caller resolved in the working tree, finish the held rebase and push. A
    later commit that conflicts in turn leaves the rebase held, its paths named."""
    repo = Path(repo_path).expanduser()
    if not _rebase_in_progress(repo):
        return {"repo": str(repo), "ok": False, "error": "no rebase in progress"}
    with _repo_lock(repo):
        refusal = _stage_all(repo)
        if refusal:
            return {"repo": str(repo), "ok": False, "rebase_in_progress": True, **refusal}
        done = _sync_git(repo, *_identity_for(repo), *NO_EDITOR, "rebase", "--continue")
        if done.returncode != 0:
            return {"repo": str(repo), "ok": False, "rebase_in_progress": True,
                    "conflicts": _conflicts(repo), "error": _said(done)}
    result: dict = {"repo": str(repo), "rebase_in_progress": False, "resolved": True}
    if push and _has_remote(repo):
        result |= _push(repo, "HEAD")  # the finished rebase put HEAD back on its branch
    result["ok"] = result.get("pushed", True)
    return result


def abort_rebase(repo_path: str) -> dict:
    """Walk away from a held rebase, leaving the repo as it was before the pull."""
    repo = Path(repo_path).expanduser()
    if not _rebase_in_progress(repo):
        return {"repo": str(repo), "ok": True, "aborted": False, "note": "no rebase in progress"}
    with _repo_lock(repo):
        aborted = _sync_git(repo, "rebase", "--abort").returncode == 0
    return {"repo": str(repo), "ok": aborted, "aborted": aborted}


def _run_sync(args: argparse.Namespace) -> dict:
    if args.abort_rebase:
        return abort_rebase(args.repo)
    if args.continue_:
        return continue_rebase(args.repo, push=not args.no_push)
    return sync(args.repo, message=args.message, push=not args.no_push, pull=not args.no_pull,
                on_conflict=args.on_conflict)


def _sync_text(result: dict, args: argparse.Namespace) -> str:
    conflicts = result.get("conflicts")
    if conflicts:
        head = (f"CONFLICTS ({len(conflicts)}) — rebase held in progress; pre-rebase remote tip "
                f"tagged {result.get('rescue_tag') or '(none)'}"
                if result["rebase_in_progress"] else
                f"CONFLICTS ({len(conflicts)}) — an unfinished merge; nothing was committed")
        return "\n".join([head, *(f"  {c['kind']:<14} {c['path']}" for c in conflicts)])
    flags = " ".join(f"{key}={result[key]}" for key in
                     ("committed", "pulled", "pushed", "resolved", "aborted", "ok")
                     if key in result)
    why = _why_stopped(result, args)
    return flags + (f"  [{why}]" if why else "")


def _why_stopped(result: dict, args: argparse.Namespace) -> str:
    """Which step stopped a sync, or why one did not run: the flags alone cannot say. "" when
    every step ran, or for a result that is not a sync's own."""
    if result.get("commit_error"):
        return "commit refused (see commit_error) — nothing was pushed"
    if result.get("had_changes") is False:   # absent, when staging itself was refused
        return "nothing to commit — working tree clean"
    if result.get("push_attempted"):
        return "" if result["pushed"] else "push failed (see push_error)"
    if "push_attempted" not in result or not result["committed"]:
        return ""
    if args.no_push:
        return "not pushed — --no-push was given"
    if not _has_remote(Path(args.repo).expanduser()):
        return "not pushed — no remote configured"
    return "not pushed — the push step did not run"


# ----------------------------------------------------------------------------- inspect ---

def inspect(repo_path: str, path: str | None = None) -> dict:
    """Read-only repository state: HEAD, short status, full textual diff, untracked files."""
    repo = Path(repo_path).expanduser()
    if not repo.exists():
        raise BadCallError(f"no such path: {repo}")

    def read(*args: str) -> str:
        return _out(repo, *args, timeout=None)

    try:
        untracked = read("ls-files", "--others", "--exclude-standard", "-z").split("\0")
        return {"head": read("rev-parse", "HEAD").strip(),
                "status": read("status", "--short"),
                "diff": read("diff", "HEAD", "--no-ext-diff", *(["--", path] if path else [])),
                "untracked": [p for p in untracked if p]}
    except GitError as exc:
        raise GitError(f"cannot inspect {repo}: {exc}") from exc


# --------------------------------------------------------------------------------- tag ---

#: Git's own rules for a tag name, narrowed to what can be read neither as an option, nor as a
#: pathspec, nor as a revision range.
_TAG_NAME_RE = re.compile(r"(?!.*\.\.)(?!.*\.lock\Z)[A-Za-z0-9][A-Za-z0-9._/+-]*\Z")


def _tag_list(repo: Path) -> list[dict]:
    """Every tag, newest first, with the object it names and whether it is annotated."""
    out = _git(repo, "for-each-ref", "--sort=-creatordate",
               "--format=%(refname:short)%09%(objectname)%09%(objecttype)", "refs/tags",
               timeout=None).stdout
    rows = (line.split("\t") for line in out.splitlines())
    return [dict(zip(("tag", "object", "type"), row, strict=True)) for row in rows]


def tag(repo_path: str, name: str | None = None, at: str = "HEAD", message: str = "",
        push: bool = False, force: bool = False) -> dict:
    """Create (or move, or without `name` list) an annotated tag, and optionally push it.

    Idempotent, so a release step can be re-run: the same call twice is `existed` and ok. A
    name that already points SOMEWHERE ELSE is refused without `force`, since moving a
    published tag changes what a version means.
    """
    repo = _work_tree(repo_path)
    if not name:
        return {"repo": str(repo), "tags": _tag_list(repo), "ok": True}
    if not _TAG_NAME_RE.match(name):
        raise ValueError(f"refusing tag name {name!r}: letters, digits and . _ / + - only, "
                         "it must start with a letter or digit, and `..` is not allowed")
    sha = _commit_sha(repo, at)
    if not sha:
        raise ValueError(f"{at!r} does not name a commit in {repo}")
    existed = name in {t["tag"] for t in _tag_list(repo)}
    result: dict = {"repo": str(repo), "tag": name, "at": at, "sha": sha,
                    "existed": existed, "created": False, "pushed": False}
    if existed and not force:
        pointed = _git(repo, "rev-list", "-n1", f"refs/tags/{name}").stdout.strip()
        result["points_at"] = pointed
        if pointed != sha:
            return {**result, "ok": False,
                    "error": f"tag {name} exists and points at {pointed[:10]}, not {sha[:10]} "
                             "— pass --force to move it"}
    else:
        made = _git(repo, *_identity_for(repo), "tag", "-a", *(["-f"] if force else []),
                    "-m", message or name, name, sha)
        if made.returncode != 0:
            return {**result, "ok": False, "error": _said(made)}
        result["created"] = True
    if push:
        if not _has_remote(repo):
            return {**result, "ok": False,
                    "error": "no remote configured, so there is nowhere to push the tag"}
        done = _sync_git(repo, "push", *(["--force"] if force else []), "origin", "--",
                         f"refs/tags/{name}:refs/tags/{name}")
        result["pushed"] = done.returncode == 0
        if done.returncode != 0:
            result["push_error"] = _said(done)
    result["ok"] = result["pushed"] or not push
    return result


def _tag_text(result: dict, _args: argparse.Namespace) -> str:
    if "tags" in result:
        return "\n".join(f"{t['object'][:10]}  {t['type']:<6} {t['tag']}"
                         for t in result["tags"])
    return " ".join(f"{key}={result[key]}" for key in
                    ("tag", "sha", "created", "existed", "pushed", "ok") if key in result)


# ------------------------------------------------------------------------ fast-forward ---

def fast_forward(repo_path: str, to: str, expect: str = "", fetch: bool = False) -> dict:
    """Advance a CLEAN checkout to one exact descendant commit, never rebase or stage it."""
    repo = _work_tree(repo_path)
    with _repo_lock(repo):
        before = _commit_sha(repo, "HEAD")
        result: dict = {"repo": str(repo), "before": before, "to": to,
                        "advanced": False, "ok": False}

        def refuse(why: str) -> dict:
            return {**result, "error": why}

        if not before:
            return refuse("cannot resolve HEAD")
        status = _sync_git(repo, "status", "--porcelain", "--untracked-files=all")
        if status.returncode != 0:
            return refuse(_said(status, None))
        if status.stdout.strip():
            return refuse("checkout is not clean; no staging or commit was attempted")
        mismatch = _expect_mismatch(repo, before, expect) if expect else ""
        if mismatch:
            return refuse(mismatch)
        if _rebase_in_progress(repo):
            return refuse("a rebase is in progress")
        if fetch:
            got = _sync_git(repo, "fetch", "--quiet", "origin")
            if got.returncode != 0:
                return refuse("fetch failed: " + _said(got, 500))
        target = _commit_sha(repo, to)
        if not target:
            return refuse(f"{to!r} does not name a commit")
        result["target"] = target
        if _sync_git(repo, "merge-base", "--is-ancestor", before, target).returncode != 0:
            return refuse("target is not a descendant of HEAD; divergence is refused")
        merged = _sync_git(repo, "merge", "--ff-only", "--no-edit", target)
        if merged.returncode != 0:
            return refuse("fast-forward failed: " + _said(merged, 500))
        result.update(after=_commit_sha(repo, "HEAD"), advanced=target != before)
        if result["after"] != target or not _is_clean(repo):
            return refuse("post-fast-forward HEAD or clean-tree verification failed")
        return {**result, "ok": True}


# ---------------------------------------------------------------------------- branches ---

def branches(repo_path: str, remote: str = "origin", base: str = "main",
             prune_shipped: bool = False) -> dict:
    """Fetch and list every remote head but `base` with its unshipped commit count; with
    `prune_shipped`, delete those that have none."""
    if remote.startswith("-") or base.startswith("-"):
        raise ValueError("remote and base cannot start with '-'")
    repo = Path(repo_path).expanduser().resolve()
    _out(repo, "fetch", "--prune", remote, f"+refs/heads/*:refs/remotes/{remote}/*")
    rows = []
    for line in _out(repo, "ls-remote", "--heads", remote).splitlines():
        sha, ref = line.split(None, 1)
        name = ref.removeprefix("refs/heads/")
        if name != base:
            committed_at = int(_out(repo, "show", "-s", "--format=%ct", sha))
            rows.append({"branch": name, "commit": sha,
                         "unshipped": _count_unshipped(repo, base, sha),
                         "age_days": round((time.time() - committed_at) / 86400, 2),
                         "deleted_remote": False, "deleted_local": False})
    for row in rows:
        if prune_shipped and not row["unshipped"] and row["branch"] not in {"main", "master"}:
            _delete_shipped(repo, remote, base, row)
    return {"remote": remote, "base": base, "branches": rows}


def _delete_shipped(repo: Path, remote: str, base: str, row: dict) -> None:
    """Delete one shipped head on the remote, and the local branch of that name unless it
    holds work of its own; `row` records what happened."""
    name, ref = row["branch"], f"refs/heads/{row['branch']}"
    # The lease refuses the deletion if someone pushed after the inventory.
    _out(repo, "push", f"--force-with-lease={ref}:{row['commit']}", remote, f":{ref}")
    if _out(repo, "ls-remote", "--heads", remote, ref).strip():
        raise GitError(f"remote branch still exists: {name}")
    row["deleted_remote"] = True
    if _git(repo, "rev-parse", "--verify", ref).returncode != 0:
        return
    if _has_unshipped(repo, base, ref):
        row["local_retained_reason"] = "local branch has unshipped commits"
        return
    done = _git(repo, "branch", "-D", "--", name)
    row["deleted_local"] = done.returncode == 0
    if done.returncode != 0:
        row["local_retained_reason"] = done.stderr.strip()


# ---------------------------------------------------------------------------- worktree ---

def worktree(repo_path: str, operation: str, path: str | None = None,
             branch: str | None = None, at: str = "HEAD") -> dict:
    if operation != "list" and not path:
        raise BadCallError("add and remove require PATH")
    if operation == "add" and not branch:
        raise BadCallError("add requires --branch NAME (an explicitly named new branch)")
    if at.startswith("-") or (branch or "").startswith("-"):
        raise BadCallError("ref and branch cannot start with '-'")
    repo = Path(repo_path).expanduser().resolve()
    if not path or operation == "list":
        output = _out(repo, "worktree", "list", "--porcelain")
    else:
        # A relative PATH is the repo's, as `git -C` reads it, never this process's cwd.
        where = str((repo / Path(path).expanduser()).resolve())
        output = (_worktree_add(repo, where, branch, at) if operation == "add" and branch
                  else _worktree_remove(repo, where, branch))
    return {"ok": True, "operation": operation, "output": output}


def _worktree_add(repo: Path, where: str, branch: str, at: str) -> str:
    """Check `branch` out at `where`: created at `at`, or attached at its own tip when it
    exists. An `at` for an existing branch is refused rather than ignored."""
    ref = f"refs/heads/{branch}"
    if _git(repo, "rev-parse", "--verify", "--quiet", ref).returncode != 0:
        return _out(repo, "worktree", "add", "-b", branch, where, at)
    if at != "HEAD":
        raise ValueError(f"branch {branch!r} already exists, so it is attached at its own tip; "
                         f"--at {at!r} would be ignored. Drop --at, or pass a new branch name.")
    _out(repo, "worktree", "prune")    # a worktree whose directory vanished still holds it
    return _out(repo, "worktree", "add", where, branch)


def _worktree_remove(repo: Path, where: str, branch: str | None) -> str:
    """Remove the worktree, and `branch` with it when it holds no unshipped work. Never
    forced, so git refuses to remove dirty or untracked work."""
    if branch:
        actual = _out(where, "symbolic-ref", "--short", "HEAD").strip()
        if actual != branch:
            raise ValueError(f"worktree branch is {actual!r}, not {branch!r}")
        if _has_unshipped(repo, "HEAD", f"refs/heads/{branch}"):
            raise ValueError("branch has unshipped commits; remove without --branch")
    output = _out(repo, "worktree", "remove", where)
    return output + (_out(repo, "branch", "-d", "--", branch) if branch else "")


# ------------------------------------------------------------------------------ reword ---

def reword(repo_path: str, expect: str, message: str, base_ref: str = "origin/main") -> dict:
    """Reword an unshipped tip, preserving its author, tree and pending edits; never push. A
    repo with no remote has shipped nothing, so only `expect` guards it."""
    if not message.strip() or base_ref.startswith("-"):
        raise ValueError("provide --expect SHA, a nonempty --message and a valid --base-ref")
    repo = Path(repo_path).expanduser().resolve()
    with _repo_lock(repo):
        head = _out(repo, "rev-parse", "HEAD").strip()
        mismatch = _expect_mismatch(repo, head, expect)
        if mismatch:
            raise ValueError(mismatch)
        if _has_remote(repo):
            _out(repo, "fetch", "origin")
            base = _out(repo, "rev-parse", "--verify", "--end-of-options", base_ref).strip()
            if _git(repo, "merge-base", "--is-ancestor", head, base).returncode == 0:
                raise ValueError("the tip is already shipped on the base ref; reword refused")
        kept = _reword_invariants(repo)
        done = _git(repo, *_identity_for(repo), "commit", "--amend", "--only", "-m", message)
        if done.returncode != 0:
            raise GitError(_said(done, None))
        for what, now in _reword_invariants(repo).items():
            if now != kept[what]:
                raise RuntimeError(f"reword changed the {what}")
        return {"ok": True, "old_head": head, "head": _out(repo, "rev-parse", "HEAD").strip(),
                "tree": kept["committed tree"].strip(), "author_preserved": True,
                "pending_edits_preserved": True, "pushed": False}


def _reword_invariants(repo: Path) -> dict[str, str]:
    """Everything about the repo that rewording its tip must leave as it was."""
    return {"committed tree": _out(repo, "rev-parse", "HEAD^{tree}"),
            "original author": _out(repo, "show", "-s", "--format=%an <%ae>%n%aI", "HEAD"),
            "pending index": _out(repo, "write-tree"),
            "pending worktree status": _out(repo, "status", "--porcelain", "-uall")}


# ----------------------------------------------------------------------- apply-commits ---

def apply_commits(repo_path: str, refs: list[str], expect: str) -> dict:
    """Replay commits into a clean checkout WITHOUT committing them, or change nothing."""
    repo = _work_tree(repo_path)
    with _repo_lock(repo):
        before = _commit_sha(repo, "HEAD")
        result: dict = {"repo": str(repo), "before": before, "ok": False, "applied": []}
        if not before or _expect_mismatch(repo, before, expect):
            return {**result, "error": "HEAD does not match --expect; nothing changed"}
        if not _is_clean(repo) or _rebase_in_progress(repo):
            return {**result, "error": "checkout must be clean with no rebase in progress"}
        for marker in ("CHERRY_PICK_HEAD", "MERGE_HEAD"):
            path = _sync_git(repo, "rev-parse", "--git-path", marker).stdout.strip()
            if path and (repo / path).exists():
                return {**result, "error": f"{marker} exists; nothing changed"}
        commits = [_commit_sha(repo, ref) for ref in refs]
        if "" in commits:
            unknown = refs[commits.index("")]
            return {**result, "error": f"{unknown!r} is not a commit; nothing changed"}
        picked = _sync_git(repo, "cherry-pick", "--no-commit", *commits)
        if picked.returncode != 0:
            # The checkout was clean, so every pending edit is this call's own to discard.
            quit_done = _sync_git(repo, "cherry-pick", "--quit")
            reset = _sync_git(repo, "reset", "--hard", before)
            return {**result, "error": _said(picked, None),
                    "restored": reset.returncode == 0 and _is_clean(repo),
                    "sequencer_quit": quit_done.returncode == 0}
        after = _commit_sha(repo, "HEAD")
        diff = _sync_git(repo, "diff", "--stat", "HEAD")
        return {**result, "ok": after == before and diff.returncode == 0, "after": after,
                "applied": commits, "diff_stat": diff.stdout.strip()}


# ------------------------------------------------------------------------ command line ---

def _given(value: str) -> str:
    """An argument that has to say something: an empty one is a bad call, not a path."""
    if not value:
        raise argparse.ArgumentTypeError("must not be empty")
    return value


def _clone_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("url", metavar="URL", type=_given,
                   help="repository URL (https, ssh, or local file path)")
    p.add_argument("target", metavar="TARGET_DIR", type=_given,
                   help="target directory (created if missing)")
    p.add_argument("--depth", type=int, default=0, help="shallow clone depth (0 = full)")


def _log_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", nargs="?")
    p.add_argument("--repo", dest="repo_flag", metavar="REPO", help="the repo, as a flag")
    p.add_argument("--since", "--since-commit", metavar="REF", help="only what came after REF")
    p.add_argument("--max", "--limit", type=int, default=20, metavar="N",
                   help="newest N commits (default 20; not applied with --since)")
    p.add_argument("--path", "--file", dest="paths", action="append", metavar="PATHSPEC",
                   help="restrict to commits touching this path (git pathspec; repeatable)")


def _run_log(args: argparse.Namespace) -> dict:
    repo = args.repo or args.repo_flag
    if not repo:
        raise BadCallError("repo required: gu git log <repo>")
    return log(repo, since=args.since, max_n=args.max, paths=args.paths)


def _restore_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO_PATH", type=_given)
    p.add_argument("files", nargs="*", metavar="FILE",
                   help="specific paths to restore, staged or not; one HEAD lacks is deleted "
                        "(default: every path HEAD has, and nothing else)")


def _sync_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO_PATH", type=_given)
    p.add_argument("-m", "--message", default="", help="commit message (default 'sync')")
    p.add_argument("--no-push", action="store_true", help="do not push")
    p.add_argument("--no-pull", action="store_true", help="do not pull remote updates")
    p.add_argument("--on-conflict", choices=("abort", "hold"), default="abort",
                   help="hold: leave the rebase in progress and report the conflicts, so a "
                        "shell-less caller can resolve them in the working tree")
    p.add_argument("--continue", dest="continue_", action="store_true",
                   help="stage resolutions and finish a held rebase, then push")
    p.add_argument("--abort-rebase", action="store_true",
                   help="discard a held rebase; the repo returns to its pre-pull state")


def _inspect_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO", type=_given)
    p.add_argument("--path", help="scope the diff to one pathspec")


def _tag_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO", type=_given)
    p.add_argument("name", nargs="?", metavar="NAME",
                   help="the tag to create; omit it to LIST the repository's tags")
    p.add_argument("--at", default="HEAD", metavar="REF",
                   help="the commit to tag (default HEAD) — a sha, branch or tag")
    p.add_argument("-m", "--message", default="", help="the annotation (default: the tag name)")
    p.add_argument("--push", action="store_true", help="push the tag to origin")
    p.add_argument("--force", action="store_true",
                   help="move a tag that exists and points elsewhere")


def _fast_forward_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO", type=_given)
    p.add_argument("--to", required=True, type=_given, metavar="REF")
    p.add_argument("--expect", default="", metavar="SHA", help="refuse unless HEAD is this commit")
    p.add_argument("--fetch", action="store_true", help="fetch origin first")


def _branches_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO", type=_given)
    p.add_argument("--remote", default="origin")
    p.add_argument("--base", default="main")
    p.add_argument("--prune-shipped", action="store_true",
                   help="delete the heads whose every commit has a patch-equivalent on --base")


def _worktree_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO", type=_given)
    p.add_argument("operation", choices=("list", "add", "remove"))
    p.add_argument("path", nargs="?", metavar="PATH")
    p.add_argument("--branch", metavar="NAME")
    p.add_argument("--at", default="HEAD", metavar="REF")


def _reword_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO", type=_given)
    p.add_argument("--expect", required=True, type=_given, metavar="SHA")
    p.add_argument("--message", required=True, type=_given, metavar="TEXT")
    p.add_argument("--base-ref", default="origin/main", metavar="REF")


def _apply_commits_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo", metavar="REPO", type=_given)
    p.add_argument("--commit", action="append", required=True, metavar="REF",
                   help="a commit to replay (repeatable, in order)")
    p.add_argument("--expect", required=True, type=_given, metavar="SHA")


def _named(*keys: str) -> Callable[[dict], list[str]]:
    """The stderr lines for a result that names a failure under any of `keys`."""
    return lambda result: [f"{key}: {result[key]}" for key in keys if result.get(key)]


def _silent(_result: dict) -> list[str]:
    return []


@dataclass(frozen=True)
class Verb:
    """One verb: what it accepts, what it does, and how `main` reports its result."""

    about: str
    arguments: Callable[[argparse.ArgumentParser], None]
    run: Callable[[argparse.Namespace], dict]
    #: The report without --json; None prints JSON either way.
    text: Callable[[dict, argparse.Namespace], str] | None = None
    #: What a result says went wrong, a line each, for stderr.
    complaints: Callable[[dict], list[str]] = _silent
    indent: int | None = 2
    #: Whether a shortened flag (`--no-pus`) is read as the one it abbreviates.
    abbreviations: bool = False


VERBS = {
    "clone": Verb(
        "Clone a git repository.", _clone_arguments,
        lambda a: clone(a.url, a.target, depth=a.depth),
        text=lambda r, _: (f"cloned {r['url']} -> {r['target']} "
                           f"({r['branch']}, {r['files']} files)"),
        indent=None, abbreviations=True),
    "log": Verb("List commits with their churn.", _log_arguments, _run_log,
                text=_log_text, abbreviations=True),
    "restore": Verb(
        "Discard uncommitted edits, restoring HEAD.", _restore_arguments,
        lambda a: restore(a.repo, files=a.files),
        text=lambda r, _: f"restored={r['restored']} removed={r['removed']} ok={r['ok']}",
        complaints=lambda r: [f"error: {e['path']}: {e['error']}" for e in r.get("errors", [])],
        indent=None, abbreviations=True),
    "sync": Verb("Commit + pull + push a repo.", _sync_arguments, _run_sync, text=_sync_text,
                 complaints=_named("commit_error", "pull_error", "push_error", "error"),
                 indent=None, abbreviations=True),
    "inspect": Verb("HEAD, status, diff and untracked files.", _inspect_arguments,
                    lambda a: inspect(a.repo, a.path)),
    "tag": Verb("Create an annotated tag (or list tags), optionally pushing it.", _tag_arguments,
                lambda a: tag(a.repo, a.name, at=a.at, message=a.message, push=a.push,
                              force=a.force),
                text=_tag_text, complaints=_named("error", "push_error"), indent=None),
    "fast-forward": Verb("Advance a clean checkout to a descendant.", _fast_forward_arguments,
                         lambda a: fast_forward(a.repo, a.to, expect=a.expect, fetch=a.fetch)),
    "branches": Verb("List the remote heads; prune shipped ones.", _branches_arguments,
                     lambda a: branches(a.repo, remote=a.remote, base=a.base,
                                        prune_shipped=a.prune_shipped)),
    "worktree": Verb("List, add or remove a linked worktree.", _worktree_arguments,
                     lambda a: worktree(a.repo, a.operation, a.path, branch=a.branch, at=a.at)),
    "reword": Verb("Reword an unshipped tip commit.", _reword_arguments,
                   lambda a: reword(a.repo, a.expect, a.message, a.base_ref)),
    "apply-commits": Verb("Replay commits without committing them.", _apply_commits_arguments,
                          lambda a: apply_commits(a.repo, a.commit, a.expect)),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gu git")
    verbs = parser.add_subparsers(dest="verb", required=True)
    for name, verb in VERBS.items():
        p = verbs.add_parser(name, description=verb.about, help=verb.about,
                             allow_abbrev=verb.abbreviations)
        verb.arguments(p)
        p.add_argument("--json", action="store_true", help="print the result as JSON")
    return parser


def selftest() -> int:
    """The main verbs once each against a throwaway origin; tests/seeds/test_git_util*.py in the
    scheduler's repository holds the scenarios."""
    with tempfile.TemporaryDirectory() as tmp:
        origin, repo = Path(tmp) / "origin.git", Path(tmp) / "repo"
        _out(None, "init", "-q", "--bare", "-b", "main", str(origin))
        assert clone(str(origin), str(repo))["files"] == 0
        (repo / "f.txt").write_text("one\n", encoding="utf-8")
        first = sync(str(repo), message="first", pull=False)
        assert first["ok"], first
        assert first["pushed"], first
        (repo / "f.txt").write_text("two\n", encoding="utf-8")
        assert "+two" in inspect(str(repo))["diff"]
        assert restore(str(repo))["ok"]
        assert (repo / "f.txt").read_text(encoding="utf-8") == "one\n"
        assert [c["subject"] for c in log(str(repo))["commits"]] == ["first"]
        assert tag(str(repo), "v1", push=True)["pushed"]
        # a conflict is held, and never recorded with its markers
        other = Path(tmp) / "other"
        clone(str(origin), str(other))
        for tree, text in ((other, "theirs\n"), (repo, "ours\n")):
            (tree / "f.txt").write_text(text, encoding="utf-8")
        assert sync(str(other), message="theirs")["ok"]
        held = sync(str(repo), message="ours", on_conflict="hold")
        assert held["conflicts"] == [{"path": "f.txt", "kind": "both-modified"}], held
        assert "conflict markers" in continue_rebase(str(repo))["error"]
        (repo / "f.txt").write_text("both\n", encoding="utf-8")
        done = continue_rebase(str(repo))
        assert done["ok"], done
        assert done["pushed"], done
    print("selftest: ok", file=sys.stderr)
    return 0


def main() -> int:
    signal.signal(signal.SIGTERM, _hand_on_sigterm)
    argv = sys.argv[1:]
    if argv[:1] == ["selftest"] or "--selftest" in argv[:2]:
        return selftest()
    if not argv or argv[0] not in VERBS:
        print(USAGE, file=sys.stderr)
        return 2
    args = build_parser().parse_args(argv)
    verb = VERBS[args.verb]
    try:
        result = verb.run(args)
        report = (json.dumps(result, indent=verb.indent) if args.json or verb.text is None
                  else verb.text(result, args))
    except BadCallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if report:
        print(report)
    for line in verb.complaints(result):
        print(line, file=sys.stderr)
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
