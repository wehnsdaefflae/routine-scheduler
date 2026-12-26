"""Git for every repo the instance versions: the shared library repo and each routine's own.

Every git call is `git()`; every write is `commit()`, or `writing()` for a multi-step one.
Writers take a per-repo file lock and stage only their own paths, so one writer's `add` never
sweeps a sibling's uncommitted file into its commit. No call reads the repository's own config or
hooks, which a run can write: it works through `ownview`, and only in the repository ROOTED at the
directory it is given, never in one further up. A git out of time is TERMINATED by
process group, never killed outright — git deletes its lockfiles on SIGTERM and cannot after
SIGKILL. A commit that does not land is never silent: it answers `Commit` and files a health
event, and an index lock `indexlock` proves stale is removed before the write.
"""

from __future__ import annotations

import contextlib
import logging
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from rsched.core import procgroup
from rsched.core.paths import atomic_write, file_lock, repo_lock_path
from rsched.health.log import log_health_event

from . import indexlock, ownview

log = logging.getLogger("rsched.git.libgit")

#: Seconds one git call may run unless its caller passes a `timeout` of its own.
_TIMEOUT = 30
#: Added to every call's environment, so a READ (`status`) never takes the index lock to write
#: a refreshed index back: it can neither leave a lock behind nor fail a concurrent writer. And
#: nobody is there to answer a credential prompt, so one fails instead of hanging.
_ENV = {"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}

#: The neutral identity for every managed repo — the user's real name never authors a commit.
#: Two shapes for the two idioms: persisted `git config` pairs (repo init) and per-invocation
#: `-c` flags (commits in repos that may lack the persisted config).
GIT_USER = "routine-scheduler"
GIT_EMAIL = "noreply@routine-scheduler.local"
IDENTITY_PAIRS = (("user.name", GIT_USER), ("user.email", GIT_EMAIL))
IDENTITY_FLAGS = ("-c", f"user.name={GIT_USER}", "-c", f"user.email={GIT_EMAIL}")


def git(home: Path, *args: str, check: bool = False,
        timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """Run `git -C home <args>` — the ONE git invoker, so timeout and check semantics cannot
    drift between modules. A network call passes its own `timeout`.

    Git runs in its own process group with no stdin; a call that outlives `timeout` is ended
    the way git can clean up after — the whole group, a hook and its children included,
    through `procgroup.terminate` — and raises `subprocess.TimeoutExpired`, as `subprocess.run`
    would. `check` raises `CalledProcessError` on a non-zero exit. Where `ownview` refuses the
    repository nothing runs, and the answer is git's own for no repository: exit 128, with why.
    """
    cmd = ["git", "-C", str(home), *args]
    limit = _TIMEOUT if timeout is None else timeout
    try:
        env = ownview.environment(home, args) | _ENV
    except ownview.RefusedError as exc:
        refused = subprocess.CompletedProcess(cmd, 128, "", f"fatal: {exc}\n")
        if check:
            refused.check_returncode()
        return refused
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=env,
                          start_new_session=True) as proc:
        try:
            out, err = proc.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            procgroup.terminate(proc)
            out, err = proc.communicate()
            raise subprocess.TimeoutExpired(cmd, limit, output=out, stderr=err) from None
        except BaseException:
            procgroup.terminate(proc)
            raise
    done = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    if check:
        done.check_returncode()
    return done


@dataclass(frozen=True)
class Commit:
    """What one commit did. `status` is the whole answer for most callers; a failure also
    names the `step` that failed (`add` or `commit`), git's own words (`error`), and the index
    lock in the way when there was one, with why it was not removed (`kept`).
    """

    status: Literal["committed", "clean", "unversioned", "failed"]
    step: Literal["", "add", "commit"] = ""
    error: str = ""
    lock: indexlock.IndexLock | None = None
    kept: str = ""

    @property
    def failed(self) -> bool:
        return self.status == "failed"

    def describe(self) -> str:
        """The failure in one line — what the log, the health event and a migration record
        carry. Empty unless it failed.
        """
        if not self.failed:
            return ""
        text = f"the commit did not land: git {self.step} failed"
        if self.lock is not None:
            text += f" on the index lock {self.lock.describe()}"
            text += f", kept because {self.kept}" if self.kept else ""
        return f"{text} ({self.error})" if self.error else text


@dataclass
class Writer:
    """A repo held for writing (`writing()`). `held` is whether its commit lock is ours;
    `blocking` is an index lock still in the way after the stale-lock check, with `kept`
    saying why it stayed — a multi-step writer refuses on it before touching the index.
    """

    home: Path
    held: bool
    routines_home: Path | None
    run_id: str
    blocking: indexlock.IndexLock | None = None
    kept: str = ""

    def commit(self, message: str, *, paths: Sequence[str] | None = None,
               exclude: Sequence[str] = (), only: bool = False, stage: bool = True) -> Commit:
        """`commit()` under this hold. `stage=False` commits what the caller already put in
        the index (a revert's `rm` + `checkout`), so an untracked file in scope is neither
        added nor counted as left behind.
        """
        result = _stage_and_commit(self.home, message, paths, exclude, only=only, stage=stage)
        if result.failed:
            lock = indexlock.inspect(self.home)
            if lock is not None:
                result = replace(result, lock=lock, kept=lock.kept_because(held=self.held))
            _not_landed(self.home, result, self.routines_home, self.run_id)
        elif result.status == "committed" and self.routines_home is not None:
            _note_foreign_origin(self.home, self.routines_home, self.run_id)
        return result


def _not_landed(home: Path, result: Commit, routines_home: Path | None, run_id: str) -> None:
    """Put a commit that did not land on record: the log and the health stream."""
    log.warning("commit in %s did not land: %s", home, result.describe())
    if routines_home is not None:
        log_health_event(routines_home, "commit_failed", routine=_subject(home), run_id=run_id,
                         detail=result.describe(), repo=str(home), step=result.step,
                         lock_age_s=round(result.lock.age_s) if result.lock is not None else None)


@contextlib.contextmanager
def writing(home: Path, *, routines_home: Path | None, run_id: str = "") -> Iterator[Writer]:
    """Hold `home`'s repo for a write: its commit lock and a clear way through git's index
    lock — a provably stale one (`indexlock`) is removed first and filed as `git_lock_cleared`;
    one that must stay is left on the writer as `blocking`. `commit()` is this plus one
    `Writer.commit`. `routines_home` is the instance whose health stream hears about it —
    None only where no instance exists yet (install-time seeding, a repo created this instant).
    Where `ownview` refuses the repository nothing is locked or removed, both being paths under
    its `.git`, and every git call of the writer fails with the reason.
    """
    home = Path(home)
    if indexlock.locate(home) is not None:
        try:
            view = ownview.open_view(home)
        except ownview.RefusedError:
            yield Writer(home, held=False, routines_home=routines_home, run_id=run_id)
            return
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            _shield_local_origin(view)
    with file_lock(repo_lock_path(home)) as held:
        writer = Writer(home, held, routines_home, run_id)
        lock = indexlock.inspect(home)
        if lock is not None:
            kept = lock.kept_because(held=held)
            if not kept and indexlock.remove(lock):
                _cleared(writer, lock)
            else:
                writer.blocking, writer.kept = lock, kept or "it changed while being removed"
        yield writer


def _cleared(writer: Writer, lock: indexlock.IndexLock) -> None:
    """Put the removal of a stale index lock on record: the log and the health stream."""
    detail = (f"removed the stale index lock {lock.describe()}: the commit lock was ours, no git "
              "process worked in the repo and the lock held no index, so a git killed mid-write "
              "left it")
    log.warning("%s", detail)
    if writer.routines_home is not None:
        log_health_event(writer.routines_home, "git_lock_cleared",
                         routine=_subject(writer.home), run_id=writer.run_id, detail=detail,
                         repo=str(writer.home), lock_age_s=round(lock.age_s))


def _subject(home: Path) -> str:
    """The name a health event files a repo under: its root directory's — a routine's slug."""
    repo = indexlock.locate(home)
    return (repo.root if repo else home).name


def commit(home: Path, message: str, *, routines_home: Path | None,
           paths: Sequence[str] | None = None, exclude: Sequence[str] = (),
           only: bool = False, run_id: str = "") -> Commit:
    """Stage (scoped to `paths` when given) and commit under the repo lock, then say what
    happened (`Commit`); a failure is logged and filed in `routines_home`'s health stream.

    A caller that changed known paths MUST pass them: the unscoped stage is for whole-tree
    operations only. `exclude` names repo-relative paths the stage must LEAVE ALONE (git's
    `:(exclude)` pathspec magic): an untracked one stays untracked, a tracked one keeps its
    committed version. `only` commits exactly `paths` (`git commit -- <paths>`), leaving
    anything else already staged out of this commit; each path must then be known to the
    worktree, the index or HEAD. `run_id` names the run a failure belongs to.
    """
    home = Path(home)
    if indexlock.locate(home) is None:
        return Commit("unversioned")
    with writing(home, routines_home=routines_home, run_id=run_id) as writer:
        return writer.commit(message, paths=paths, exclude=exclude, only=only)


def _stage_and_commit(home: Path, message: str, paths: Sequence[str] | None,
                      exclude: Sequence[str], *, only: bool, stage: bool) -> Commit:
    """The two git calls of one commit, and what they did — without the lock, the health
    event or the index-lock diagnosis, which are the `Writer`'s.
    """
    scope = [*(paths or ["."]), *(f":(exclude){p}" for p in exclude)]
    step: Literal["add", "commit"] = "add"
    error, timed_out = "", False
    try:
        added = git(home, "add", "-A", "--", *scope) if stage else None
        if added is not None and added.returncode != 0:
            error = added.stderr or added.stdout
        else:
            step = "commit"
            done = git(home, *IDENTITY_FLAGS, "commit", "-qm", message,
                       *(("--", *(paths or ())) if only else ()))
            if done.returncode == 0:
                return Commit("committed")
            error = done.stderr or done.stdout
    except subprocess.TimeoutExpired:
        error, timed_out = (f"timed out after {_TIMEOUT} s; git was terminated, which deletes "
                            "its own lock"), True
    except OSError as exc:
        error = str(exc)
    # git did not say it committed. What in scope still differs from HEAD says what happened:
    # nothing means nothing was left to commit — or, when `commit` itself ran out of time, the
    # commit landed and its post-commit push outlived the timeout. Anything means it did not.
    try:
        left = git(home, "status", "--porcelain",
                   *(() if stage else ("--untracked-files=no",)), "--", *scope)
    except (OSError, subprocess.TimeoutExpired):
        left = None
    if left is not None and left.returncode == 0 and not left.stdout.strip():
        return Commit("committed" if timed_out and step == "commit" else "clean")
    return Commit("failed", step, _first_lines(error) or "git reported no reason")


def _first_lines(text: str) -> str:
    """Git's reason in a line: its first two non-empty lines (a lock error's long advice
    follows the one that names the lock), capped for a health event's detail.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " / ".join(lines[:2])[:300]


def _config(file: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """`git config` on one config FILE — no repository is opened and no include is followed."""
    return git(Path("/"), "config", "--file", str(file), *args)


def origin_in(file: Path) -> str:
    """The `origin` URL one config file holds, or ""."""
    try:
        # `is_file`: reading a pipe planted in its place would never return
        if not file.is_file() or b"remote" not in file.read_bytes().lower():
            return ""                    # the usual case, without a process
    except OSError:
        return ""
    return _config(file, "--get", "remote.origin.url").stdout.strip()


def set_identity(home: Path) -> None:
    """Persist the neutral identity in the repository's own config, for a git a run starts."""
    view = ownview.open_view(home)
    for key, val in IDENTITY_PAIRS:
        _config(view.repo_config, key, val)


def set_origin(home: Path, url: str) -> None:
    """Make `url` the repository's origin: the one engine-side pushes go to (its view), and the
    one its own config shows to a run's git. Only the operator's word may reach this.
    """
    view = ownview.open_view(home)
    settings = {"url": url, "fetch": "+refs/heads/*:refs/remotes/origin/*"}
    _write_origin(view.repo_config, settings)
    # A push to a directory runs git THERE, on a repository a run may be able to write.
    _config(view.config, "--unset-all", "remote.origin.receivepack")
    if _is_local(url):
        settings["receivepack"] = _LOCAL_RECEIVE_PACK
    _write_origin(view.config, settings)


def _write_origin(file: Path, settings: dict[str, str]) -> None:
    for key, val in settings.items():
        # `--`: a URL starting with a dash is an address, never a git option
        _config(file, "--replace-all", "--", f"remote.origin.{key}", val)


#: Receives a push into a directory on this machine without that repository's hooks, checkout or
#: configured commands. It names the real git and drops `ownview`'s guard, which would stop
#: every git that one starts.
_LOCAL_RECEIVE_PACK = ('env -u GIT_EXEC_PATH "$RSCHED_GIT" -c core.hooksPath=/dev/null '
                       "-c core.fsmonitor=false -c core.alternateRefsCommand=true "
                       "-c receive.autogc=false -c receive.denyCurrentBranch=refuse receive-pack")


def _shield_local_origin(view: ownview.View) -> None:
    """Give an origin that is a directory its `_LOCAL_RECEIVE_PACK`, which one the operator
    accepted by writing the view's `config` lacks.
    """
    url = origin_in(view.config)
    if url and _is_local(url) and b"receivepack" not in view.config.read_bytes().lower():
        _config(view.config, "--replace-all", "remote.origin.receivepack", _LOCAL_RECEIVE_PACK)


def _is_local(url: str) -> bool:
    """Whether git reads `url` as a directory: `file://`, or no scheme and no `host:path`."""
    if "://" in url:
        return url.startswith("file://")
    return ":" not in url.split("/", 1)[0]


def _note_foreign_origin(home: Path, routines_home: Path, run_id: str) -> None:
    """File, once per URL, that the repository's own config names an origin nobody gave the
    engine. The push has gone to the engine's origin or, without one, nowhere.
    """
    try:
        view = ownview.open_view(home)
        named, ours = origin_in(view.repo_config), origin_in(view.config)
        seen = view.path / "foreign-origin"
        if named in ("", ours) or (seen.is_file()
                                   and seen.read_text(encoding="utf-8") == named):
            return
        atomic_write(seen, named)
    except (OSError, ownview.RefusedError, subprocess.TimeoutExpired):
        return
    log_health_event(
        routines_home, "git_setting_ignored", routine=_subject(home), run_id=run_id,
        repo=str(home), detail=(
            f"the repository's own config names the origin {without_login(named)}, which the "
            f"engine was never given; its commits are pushed to "
            f"{without_login(ours) or 'no origin'}. If the new one is yours, accept it with: git "
            f"config --file {view.config} remote.origin.url <url>"))


def without_login(url: str) -> str:
    """`url` without the user and password it may carry."""
    scheme, sep, rest = url.partition("://")
    if not sep:
        return url
    host, slash, path = rest.partition("/")
    return f"{scheme}://{host.rpartition('@')[2]}{slash}{path}"


def init_repo(home: Path, *, remote: str = "", first_commit: str = "") -> None:
    """Initialize a managed repo the ONE way: `init -b main`, the neutral identity, an
    optional origin remote, an optional first commit. Best-effort — a directory without git
    still works, so callers proceed regardless.

    The first commit files no health event: a repo created this instant holds no stale lock,
    its failure is logged, and the next commit into it takes whatever it missed.
    """
    try:
        if not (Path(home) / ".git").exists():
            ownview.forget(home)
        git(home, "init", "-q", "-b", "main")
        set_identity(home)
        if remote:
            set_origin(home, remote)
        if first_commit:
            commit(home, first_commit, routines_home=None)
    except (OSError, subprocess.TimeoutExpired, ownview.RefusedError):
        pass


def git_log(home: Path, rel_path: str | None = None, limit: int = 20) -> list[dict[str, str]]:
    """The newest `limit` commits of the repo, or of one path in it, as `{hash, date, subject}`
    — newest first, and empty when git cannot answer.
    """
    args = ["log", f"-{limit}", "--format=%h%x09%ad%x09%s", "--date=short"]
    if rel_path:
        args += ["--", rel_path]
    try:
        r = git(home, *args, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for line in r.stdout.splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            out.append({"hash": parts[0], "date": parts[1], "subject": parts[2]})
    return out


def path_was_deleted(home: Path, rel_path: str) -> bool:
    """Was `rel_path` ever DELETED in this repo's history? What keeps a boot seed sync from
    re-installing a document the operator deleted on purpose.

    Any prior deletion counts as intent: a false positive costs one doc re-added by hand, a
    false negative a deletion that comes back at every restart. No repo or a git error answers
    False — nothing to guard.
    """
    try:
        r = git(home, "log", "--diff-filter=D", "--format=%h", "--", rel_path)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and bool(r.stdout.strip())
