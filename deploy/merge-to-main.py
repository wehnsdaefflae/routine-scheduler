#!/usr/bin/env python3
"""The ONE merge path to `main`: check the stamp, rebase, number the release, land, push.

One merger at a time holds the lease. The release NUMBER is settled from what `main` has
shipped; a gate stamp must identify and cover the candidate's bytes; what `main` gained under it
owes a re-gate if it can change a test outcome. The push carries the landed commit and whatever
local `main` already held below it. A merge that fails or is ended by SIGTERM, SIGHUP or SIGINT
puts `main` and the candidate back, unless origin holds the push or cannot say; the exit line
tells which. Stdlib only, no `rsched` import: gates, routines and people all run it.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

#: The merge lease. Never the gate lock: a candidate under test must not block one ready to land.
LEASE = Path("/tmp/rsched-merge.lock")  # noqa: S108 — a box-wide lease, not temp-file handling

#: How long to wait for the lease. A merge is seconds of work, so a longer wait means the
#: holder died without releasing — which the caller should be told, not sit through.
LEASE_WAIT_S = 300

#: Seconds one git call may run, and how long a call out of time gets to exit on SIGTERM.
GIT_TIMEOUT_S = 120
TERM_GRACE_S = 10
#: How often a running git call looks for a signal to this tool.
POLL_S = 0.1
#: How long a call that is moving a checkout may finish by itself once a signal came. Cut short
#: it leaves files half moved, which no ref tells; past this it is a hook that hangs.
SETTLE_S = 3
MOVES_A_CHECKOUT = ("rebase", "merge")
#: Seconds origin gets to say whether it holds a push that a signal ended.
ASK_ORIGIN_S = 20

#: The signals a merge answers by putting back what it moved.
ENDING_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)

#: The CHANGELOG release header, with an EM DASH; `tests/policy/test_policy.py` pins the same
#: grammar.
HEADER = re.compile(r"^## \[(\d+)\.(\d+)\.(\d+)\] — (\d{4}-\d{2}-\d{2})$", re.MULTILINE)
_DECLARED = re.compile(r'^__version__ = "([^"]+)"$', re.MULTILINE)

CHANGELOG = "CHANGELOG.md"
VERSION_FILE = "src/rsched/__init__.py"
#: The gate whose stamps this merge accepts, as `main` holds it.
GATE_SCRIPT = "deploy/gate/candidate_gate.py"

#: The release gate's stages, in the order it runs them.
STAGES = ("quality", "fast", "ui")

PROSE_SUFFIXES = (".md", ".txt", ".rst")
#: Root documents the suite holds to a contract of their own (a line cap, the header grammar,
#: the one version), so a change to either can fail a test.
ROOT_DOCS_UNDER_TEST = (CHANGELOG, "CLAUDE.md")

#: A test MODULE is a leaf — it reaches only itself — exactly when pytest collects it by name.
#: Every other Python file under tests/ (a conftest, a builder, a guard) is imported by tests
#: that do not name it. Derived from the name, because a list misses the next builder.
LEAF_TEST = re.compile(r"(^|/)test_[^/]*\.py$")
#: The directory whose leaf modules the browser stage runs; every other leaf runs in `fast`.
BROWSER_TESTS = "tests/ui/"


class MergeRefused(Exception):  # noqa: N818 — a refusal decision, not an error condition
    """The merge did not happen, and the message says what to do about it."""


class Interrupted(MergeRefused):
    """A signal ended the merge. `cut_short` is whether a git call was running and was ended;
    without it the call the merge was about to make never started.
    """

    def __init__(self, message: str, *, cut_short: bool) -> None:
        super().__init__(message)
        self.cut_short = cut_short


class OutOfTime(MergeRefused):
    """A git call outlived its clock and was terminated: what it had already done stands."""


class NotPutBack(MergeRefused):
    """The merge ended with `main` left where it is, because origin holds it or may hold it."""


@dataclass
class _Stop:
    """The signal this process was sent. The handler only records it, so nothing is cut at an
    arbitrary line: a git call and the lease wait look at `due`, which a put-back holds off.
    """

    signal: str = ""
    held_off: bool = False

    @property
    def due(self) -> bool:
        return bool(self.signal) and not self.held_off


_STOP = _Stop()


@contextlib.contextmanager
def _answering_signals() -> Iterator[None]:
    """Record the first ending signal for the block instead of dying of it. One the caller had
    ignored (`nohup`) stays ignored.
    """
    def note(signum: int, _frame: object) -> None:
        _STOP.signal = _STOP.signal or signal.Signals(signum).name

    _STOP.signal = ""
    before = {which: signal.getsignal(which) for which in ENDING_SIGNALS}
    for which, handler in before.items():
        if handler is not signal.SIG_IGN:
            signal.signal(which, note)
    try:
        yield
    finally:
        for which, handler in before.items():
            signal.signal(which, handler)


@contextlib.contextmanager
def _uninterrupted() -> Iterator[None]:
    """Run the block to its end whatever signal comes: a put-back cut short is the damage it
    exists to undo.
    """
    before, _STOP.held_off = _STOP.held_off, True
    try:
        yield
    finally:
        _STOP.held_off = before


@dataclass
class Delta:
    """A set of changed files, classed by what it can reach."""

    files: list[str] = field(default_factory=list)
    #: `prose` · `tests` · `source` — the three classes, in ascending cost.
    kind: str = "prose"
    #: The test modules to re-run when `kind` is `tests`.
    modules: list[str] = field(default_factory=list)

    @property
    def owes(self) -> str:
        """The re-gate this delta owes, in words a caller can act on."""
        if self.kind == "prose":
            return "nothing: no file main gained can change a test outcome"
        if self.kind == "tests":
            return f"the quality stage plus {' '.join(self.modules)} on the rebased tree"
        return "a full re-gate from the fast stage"

    @property
    def owed_stages(self) -> tuple[str, ...]:
        """The gate stages a stamp must have RUN to answer for this delta: none for prose,
        every stage for source, and for leaf test modules the quality stage plus each stage
        that runs one of them — a module nobody ran is not covered by a lint pass.
        """
        if self.kind == "prose":
            return ()
        if self.kind == "source":
            return STAGES
        runs = {"ui" if name.startswith(BROWSER_TESTS) else "fast" for name in self.modules}
        return tuple(stage for stage in STAGES if stage == "quality" or stage in runs)


# ---- git ----------------------------------------------------------------------------------

def _session(leader: int) -> dict[int, int]:
    """The live processes of the session `leader` opened, each with its process group. The
    session and not the group is all git started: a hook's `timeout` moves to a group of its own.
    """
    found = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError):
            # After the parenthesised name: state, parent, group, session.
            state, _parent, group, session = stat.read_text(
                encoding="utf-8", errors="replace").rpartition(")")[2].split()[:4]
            if int(session) == leader and state != "Z":
                found[int(stat.parent.name)] = int(group)
    return found


def _terminate(proc: subprocess.Popen[bytes]) -> None:
    """End git and everything it started, and wait until all of it is gone. SIGTERM, once, lets
    git remove its lock files; SIGKILL only for whatever is still there after the grace.
    """
    for group in {proc.pid, *_session(proc.pid).values()}:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(group, signal.SIGTERM)
    deadline = time.monotonic() + TERM_GRACE_S
    while live := _session(proc.pid):
        if time.monotonic() >= deadline:
            for pid in live:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
        proc.poll()
        time.sleep(0.02)
    proc.wait()


def _run_git(repo: Path, args: tuple[str, ...],
             timeout: float | None = None) -> tuple[int, bytes, bytes]:
    """One git call in a session of its own: (exit code, stdout, stderr). A read never takes
    the index lock. A call out of time, or running when a signal comes, is terminated, never
    killed outright, and has ended before this raises.
    """
    if _STOP.due:
        raise Interrupted(f"{_STOP.signal} ended the merge before git {args[0]}", cut_short=False)
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    limit = GIT_TIMEOUT_S if timeout is None else timeout
    deadline = time.monotonic() + limit
    with subprocess.Popen(["git", "-C", str(repo), *args], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                          start_new_session=True) as proc:
        try:
            while True:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    out, err = proc.communicate(timeout=POLL_S)
                    # A signal to the whole service reaches git too: its failure is that signal.
                    if proc.returncode and _STOP.due:
                        raise Interrupted(f"{_STOP.signal} ended the merge during git {args[0]}",
                                          cut_short=True)
                    return proc.returncode, out, err
                if _STOP.due:
                    if args[0] in MOVES_A_CHECKOUT:
                        with contextlib.suppress(subprocess.TimeoutExpired):
                            proc.communicate(timeout=SETTLE_S)
                    raise Interrupted(f"{_STOP.signal} ended the merge during git {args[0]}",
                                      cut_short=True)
                if time.monotonic() >= deadline:
                    raise OutOfTime(f"git {' '.join(args)} did not finish in {limit}s and was "
                                    "terminated")
        except BaseException:
            _terminate(proc)
            raise


def git(repo: Path, *args: str, check: bool = True) -> str:
    """One git call in `repo`, its stdout stripped; a failure is a refusal carrying git's words."""
    code, out, err = _run_git(repo, args)
    if check and code != 0:
        raise MergeRefused(f"git {' '.join(args)} failed (exit {code}): "
                           f"{(err or out).decode(errors='replace').strip()}")
    return out.decode(errors="replace").strip()


def _holds(repo: Path, ancestor: str, descendant: str) -> bool:
    """Whether `descendant` contains `ancestor`."""
    return _run_git(repo, ("merge-base", "--is-ancestor", ancestor, descendant))[0] == 0


def changed(repo: Path, old: str, new: str) -> list[str]:
    """Every path that differs between two commits, a rename under BOTH its names: the old name
    is a deletion, and a source file that left is a source change whatever it is called now.
    """
    names = git(repo, "diff", "--name-only", "--no-renames", f"{old}..{new}")
    return [name for name in names.splitlines() if name]


def main_worktree(start: Path) -> Path:
    """The repository's MAIN checkout, whatever directory this was invoked from.

    A candidate's worktree holds its own copy of this script, so the script's location says
    nothing: read from there, the next version would come from the candidate's own CHANGELOG
    and the fast-forward would run in the tree that already holds the branch. Git's common dir
    is the one directory every worktree shares, so its parent is the main checkout.
    """
    common = git(start, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        raise MergeRefused(f"{start} is not inside a git repository")
    return Path(common).parent


# ---- the release number -------------------------------------------------------------------

def _versions(changelog: str) -> list[tuple[int, int, int]]:
    """Every release a CHANGELOG lists, newest first."""
    return [(int(major), int(minor), int(patch))
            for major, minor, patch, _date in HEADER.findall(changelog)]


def _dotted(version: tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in version)


def newest_version(changelog: str) -> tuple[int, int, int]:
    """The newest release in a CHANGELOG, as a tuple. Refuses a file with no release header."""
    found = _versions(changelog)
    if not found:
        raise MergeRefused("CHANGELOG.md carries no '## [x.y.z] — YYYY-MM-DD' release header")
    return found[0]


def next_version(main_changelog: str) -> str:
    """The next MINOR above what `main` has shipped: the number an ordinary merge assigns, so a
    number taken while a gate ran is never a conflict anyone resolves by hand.
    """
    major, minor, _patch = newest_version(main_changelog)
    return f"{major}.{minor + 1}.0"


def main_changelog(repo: Path) -> str:
    """`main`'s OWN CHANGELOG, read out of the ref: the file in the main checkout is whatever a
    session there has edited, and only the ref says what main has SHIPPED.
    """
    return git(repo, "show", f"main:{CHANGELOG}")


def _declared(init_py: str) -> str:
    """The one `__version__` a module declares; refuses none, or more than one."""
    found = _DECLARED.findall(init_py)
    if len(found) != 1:
        raise MergeRefused(f"{VERSION_FILE} declares __version__ {len(found)} times, not once")
    return found[0]


def landing_version(shipped_log: str, base_log: str, candidate_log: str, init_py: str) -> str:
    """The number this candidate lands as, refusing one whose CHANGELOG is not a single release.

    The candidate's CHANGELOG must be its base's with exactly ONE release header added on top:
    with none the merge would renumber a release main already shipped, with two it would ship
    one number twice. That release gets the next minor above `shipped_log`'s newest — unless
    the candidate opens the next MAJOR (`N+1.0.0` over a shipped `N.x.y`, in its header and its
    `__version__` alike), which it keeps: a major is a decision the candidate carries, never a
    number the queue hands out.
    """
    base, mine = _versions(base_log), _versions(candidate_log)
    added = len(mine) - len(base)
    if added <= 0:
        raise MergeRefused(
            f"the candidate's {CHANGELOG} adds no release header of its own, so the merge "
            f"would renumber a release main already shipped: add one "
            f"'## [x.y.z] — YYYY-MM-DD' entry for this change")
    if mine[added:] != base:
        raise MergeRefused(
            f"the candidate's {CHANGELOG} changed the releases below its own header: a merge "
            f"adds one release on top and leaves every shipped one as it is")
    if added > 1:
        raise MergeRefused(
            f"the candidate's {CHANGELOG} adds {added} release headers "
            f"({', '.join(_dotted(v) for v in mine[:added])}) and a merge lands ONE release: "
            f"fold them into one entry")
    shipped = newest_version(shipped_log)
    if mine[0][0] <= shipped[0]:
        return next_version(shipped_log)
    major = f"{shipped[0] + 1}.0.0"
    if _dotted(mine[0]) != major:
        raise MergeRefused(
            f"the candidate's header says {_dotted(mine[0])}, a higher major than main's "
            f"{_dotted(shipped)}: the one major a merge keeps is {major}")
    if _declared(init_py) != major:
        raise MergeRefused(
            f"the candidate's header says {major} but {VERSION_FILE} declares "
            f"{_declared(init_py)}: a major the merge keeps is carried by both")
    return major


def renumber(changelog: str, init_py: str, version: str, today: str) -> tuple[str, str]:
    """Rewrite the candidate's TOP header and `__version__` to `version`, dated `today`. Every
    header below the top is history main already carries and stays as it is.
    """
    found = HEADER.search(changelog)
    if not found:
        raise MergeRefused("the candidate's CHANGELOG.md has no release header to renumber")
    rewritten = changelog[:found.start()] + f"## [{version}] — {today}" + changelog[found.end():]
    bumped, hits = _DECLARED.subn(f'__version__ = "{version}"', init_py)
    if hits != 1:
        raise MergeRefused(f"{VERSION_FILE} declares __version__ {hits} times, not once")
    return rewritten, bumped


def _candidate_version(repo: Path, branch: str, base: str) -> str:
    """`landing_version` for `branch` as git holds it, against `base` and what main shipped."""
    return landing_version(main_changelog(repo), git(repo, "show", f"{base}:{CHANGELOG}"),
                           git(repo, "show", f"{branch}:{CHANGELOG}"),
                           git(repo, "show", f"{branch}:{VERSION_FILE}"))


# ---- what a set of files can reach --------------------------------------------------------

def _free_prose(name: str) -> bool:
    """Whether `name` is prose that nothing reads as data: a document at the repository root
    that no test holds to a contract. Prose inside a directory belongs to a tree the product
    ships or the suite reads whole (`docs/`, the seed library, the served assets), so it can
    change a test outcome and is classed with the code beside it.
    """
    return ("/" not in name and name.endswith(PROSE_SUFFIXES)
            and name not in ROOT_DOCS_UNDER_TEST)


def classify(files: list[str]) -> Delta:
    """Class a set of changed files by the most expensive thing in it.

    Each class is about what a file can REACH: free prose reaches no assertion; a leaf test
    module reaches only itself; anything else — source, config, a conftest, a shared helper, a
    document the suite reads — reaches every test, so one such file makes the whole set source.
    """
    delta = Delta(files=sorted(files))
    modules = []
    for name in delta.files:
        if _free_prose(name):
            continue
        if not (name.startswith("tests/") and LEAF_TEST.search(name)):
            delta.kind = "source"
            return delta
        modules.append(name)
    if modules:
        delta.kind, delta.modules = "tests", modules
    return delta


# ---- the stamp ----------------------------------------------------------------------------

def gate_verdict(repo: Path, stamp: str, tree: Path) -> dict:
    """The recorded verdict of `stamp`, refusing anything that is not green over `tree`. A
    stamp covers BYTES: a verdict from another worktree says nothing about this one.
    """
    result = repo / ".audit-wt" / ".gate-evidence" / f"{stamp}.result.json"
    if not result.is_file():
        raise MergeRefused(f"gate stamp {stamp} has no recorded result at {result}")
    try:
        summary = json.loads(result.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise MergeRefused(f"gate stamp {stamp}'s result at {result} is not readable JSON "
                           f"({exc}): the gate did not finish writing it — re-gate") from None
    if summary.get("verdict") not in ("green", "flaky"):
        raise MergeRefused(f"gate {stamp} is {summary.get('verdict')!r}, not green: a merge "
                           f"lease is taken only by a candidate that passed")
    if Path(str(summary.get("root") or "")).resolve() != tree.resolve():
        raise MergeRefused(f"gate {stamp} ran over {summary.get('root')}, not {tree}")
    return summary


def _judged_clean(summary: dict, stamp: str) -> None:
    """Refuse a stamp whose tree was dirty at gate time, or not known to be clean."""
    if "dirty" not in summary:
        raise MergeRefused(
            f"gate {stamp} records no dirty list, so nothing says whether it judged a clean "
            f"tree: re-gate with deploy/gate/candidate_gate.py, which records it")
    if summary["dirty"] is None:
        raise MergeRefused(
            f"gate {stamp} could not read whether its tree was clean (git status was "
            f"unreadable): unknown is not clean — re-gate where git can answer")
    if summary["dirty"]:
        raise MergeRefused(
            f"gate {stamp} ran over a tree that was not clean (dirty: "
            f"{list(summary['dirty'])}): commit everything, re-gate, and merge with that stamp")


def _judged_by_mains_gate(repo: Path, summary: dict, stamp: str) -> None:
    """Refuse a stamp written by any gate script but the one `main` holds: a private, stale or
    edited copy applies rules this repo does not ship, and a candidate is never judged by a
    gate it changed.
    """
    script = summary.get("gate_script")
    recorded = script.get("sha256") if isinstance(script, dict) else None
    if not recorded:
        raise MergeRefused(
            f"gate {stamp} records no gate script hash, so nothing says which copy of the gate "
            f"judged it: re-gate with the main checkout's {GATE_SCRIPT}")
    code, shipped, _err = _run_git(repo, ("cat-file", "blob", f"main:{GATE_SCRIPT}"))
    if code != 0:
        raise MergeRefused(f"main holds no {GATE_SCRIPT}, so gate {stamp} cannot be checked "
                           f"against the gate this repository ships")
    mains = hashlib.sha256(shipped).hexdigest()
    if recorded != mains:
        raise MergeRefused(
            f"gate {stamp} was judged by {script.get('path')} (sha256 {recorded[:12]}), which "
            f"is not the gate script main holds ({mains[:12]}): re-gate with the main "
            f"checkout's {GATE_SCRIPT}")


def _own_renumber_only(repo: Path, gated: str, head: str, stamp: str) -> bool:
    """Whether EVERY commit between the gated head and `head` is this merge's own numbering
    commit for THIS stamp — what an attempt that died after committing leaves for the retry.
    Its trailer names the stamp, so this asks, and a hand-made bump is still ungated.
    """
    revs = [rev for rev in git(repo, "rev-list", f"{gated}..{head}").splitlines() if rev]
    return bool(revs) and all(
        f"Merge-gate-stamp: {stamp}" in git(repo, "show", "-s", "--format=%B", rev)
        for rev in revs)


def _since_the_gate(repo: Path, gated: str, branch: str, stamp: str) -> str:
    """The class of what the branch gained after the gated commit — `none` when it is the
    branch's head — refusing anything that is not prose or this merge's own numbering.
    """
    head = git(repo, "rev-parse", branch)
    if gated == head:
        return "none"
    files = changed(repo, gated, head)
    if set(files) <= {CHANGELOG, VERSION_FILE} and _own_renumber_only(repo, gated, head, stamp):
        files = []
    since = classify(files)
    if since.kind != "prose":
        raise MergeRefused(
            f"gate {stamp} covered {gated[:12]}, but {branch} is at {head[:12]} and the "
            f"{len(since.files)} files since are {since.kind}: owed is {since.owes}")
    return since.kind


def stamp_covers(repo: Path, summary: dict, branch: str, stamp: str) -> dict:
    """Refuse a stamp that does not identify and cover the bytes this merge would land.

    Four checks, each named in its refusal: the tree was CLEAN at gate time (unknown is not
    clean); the stamp was written by the GATE main holds; the COMMIT it gated is the branch's
    head, or everything since owes nothing; and it RAN the stages the candidate's own delta
    owes — read from the verdict, never inferred from the mode, which a `--from ui` resume
    also carries. A stamp missing a field is refused, never guessed green.
    """
    _judged_clean(summary, stamp)
    gated = summary.get("commit")
    if not gated:
        raise MergeRefused(
            f"gate {stamp} records no commit, so nothing says which bytes it covered: re-gate "
            f"with deploy/gate/candidate_gate.py, which records the gated head")
    _judged_by_mains_gate(repo, summary, stamp)
    since = _since_the_gate(repo, gated, branch, stamp)
    if "stages_run" not in summary:
        raise MergeRefused(
            f"gate {stamp} does not say which stages it ran, so a resumed or partial gate "
            f"cannot be told from a whole one: re-gate with deploy/gate/candidate_gate.py")
    mine = classify(changed(repo, git(repo, "merge-base", branch, "main"), branch))
    ran, owed = set(summary["stages_run"] or ()), mine.owed_stages
    missing = [stage for stage in owed if stage not in ran]
    if missing:
        raise MergeRefused(
            f"gate {stamp} ran {sorted(ran) or 'no release stage'}, and this candidate's delta "
            f"is {mine.kind}, which owes {list(owed)}: {missing} never ran — "
            f"re-gate those stages")
    return {"gated_commit": gated, "commits_since": since, "stages_run": sorted(ran),
            "owed_stages": list(owed)}


# ---- plan and merge -----------------------------------------------------------------------

@contextlib.contextmanager
def leased(wait_s: int = LEASE_WAIT_S) -> Iterator[None]:
    """Hold the merge lease for the block, or refuse after `wait_s`."""
    with LEASE.open("a+") as handle:
        deadline = time.monotonic() + wait_s
        while True:
            if _STOP.due:
                raise Interrupted(f"{_STOP.signal} ended the wait for the merge lease",
                                  cut_short=False)
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise MergeRefused(f"another merge holds {LEASE} after {wait_s}s — read it "
                                       f"for who, and whether that process still exists") from None
                time.sleep(2)
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()} {time.time():.0f}\n")
        handle.flush()
        yield


def plan(repo: Path, tree: Path, branch: str) -> dict:
    """What this candidate would land: its base, what `main` gained under it, its number.
    Reads refs and objects only — no fetch, no write.

    The delta is EVERYTHING main gained since the base. A file the candidate changed too is in
    it: the candidate's stamp judged its own version of that file, never the two together.
    """
    base = git(repo, "merge-base", branch, "main")
    delta = classify(changed(repo, base, "main"))
    return {"repo": str(repo), "tree": str(tree), "branch": branch, "base": base,
            "main": git(repo, "rev-parse", "main"), "branch_head": git(repo, "rev-parse", branch),
            "delta": {"kind": delta.kind, "files": delta.files, "modules": delta.modules,
                      "owes": delta.owes},
            "version": _candidate_version(repo, branch, base)}


def _admit(repo: Path, tree: Path, branch: str, stamp: str, verdict: dict) -> tuple[dict, dict]:
    """Every check that reads `main` or the branch: (the plan, what the stamp covers), or the
    refusal. Run once before the lease, so a refusal is not kept waiting, and again under it,
    because `main` can move while a merge waits.
    """
    on = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if on != "main":
        raise MergeRefused(f"the main checkout has {on} checked out, not main: the fast-forward "
                           "would land on the wrong branch")
    held = git(tree, "rev-parse", "--abbrev-ref", "HEAD")
    if held != branch:
        raise MergeRefused(f"the candidate tree {tree} has {held} checked out, not {branch}: "
                           "the rebase and the numbering would go to a branch nobody is merging")
    if _holds(repo, branch, "main"):
        raise MergeRefused(
            f"main already holds {branch} ({git(repo, 'rev-parse', branch)[:12]}), so there is "
            f"nothing to merge. If an earlier merge moved main and its push did not land, "
            f"compare main with origin/main: `git push origin main` lands it")
    covered = stamp_covers(repo, verdict, branch, stamp)
    ahead = plan(repo, tree, branch)
    delta = ahead["delta"]
    # One stamp describes one tree, and its stages ran before these files existed — so no stamp
    # of this candidate answers for them, whatever tier it is.
    if delta["kind"] != "prose":
        raise MergeRefused(
            f"main gained {delta['kind']} changes this candidate never gated "
            f"({len(delta['files'])} files): gate {stamp} ran {covered['stages_run']} over "
            f"{covered['gated_commit'][:12]}, which predates them. "
            f"Rebase onto main, re-gate, and merge with that stamp "
            f"(owed otherwise: {delta['owes']})")
    return ahead, covered


def _in_step_with_origin(repo: Path) -> None:
    """Refuse while `origin/main` holds commits local `main` lacks: the number would be read
    from a main that is not the newest, and the push would be rejected however often retried.
    """
    if _holds(repo, "origin/main", "main"):
        return
    raise MergeRefused(
        f"origin/main ({git(repo, 'rev-parse', 'origin/main')[:12]}) holds commits local main "
        f"({git(repo, 'rev-parse', 'main')[:12]}) does not: bring the main checkout up to it "
        f"(`git merge --ff-only origin/main`), then rebase the candidate, re-gate, and merge "
        f"with that stamp")


def _rebase(tree: Path) -> None:
    """Rebase the candidate onto `main`, leaving the tree as it was when that fails."""
    try:
        git(tree, "rebase", "main")
    except Interrupted:
        raise
    except MergeRefused as conflict:
        with _uninterrupted():
            git(tree, "rebase", "--abort", check=False)
        raise MergeRefused(
            f"the candidate does not rebase onto main ({conflict}). The rebase was aborted and "
            f"the tree is as it was: rebase it by hand, re-gate, and merge with that stamp"
        ) from None


def _number(tree: Path, version: str, stamp: str, delta: dict) -> None:
    """Write `version` into the candidate and commit it with the trailer that records which
    stamp covers the landed bytes. The commit is made even when no byte changes: it is where
    the stamp is recorded.
    """
    changelog, init = tree / CHANGELOG, tree / VERSION_FILE
    old_log, old_init = changelog.read_text(encoding="utf-8"), init.read_text(encoding="utf-8")
    carried = _dotted(newest_version(old_log))
    new_log, new_init = renumber(old_log, old_init, version, time.strftime("%Y-%m-%d"))
    changelog.write_text(new_log, encoding="utf-8")
    init.write_text(new_init, encoding="utf-8")
    git(tree, "add", "--", CHANGELOG, VERSION_FILE)
    subject = (f"The merge records the gate of this candidate, already {version}"
               if carried == version and _declared(old_init) == version
               else f"The merge assigns this candidate {version}")
    git(tree, "commit", "-q", "--allow-empty", "-m", f"{subject}\n\n"
        f"Merge-gate-stamp: {stamp}\nMerge-delta-class: {delta['kind']}\n"
        f"Merge-delta-answer: {delta['owes']}\n")


def _put_back(repo: Path, tree: Path, branch: str, was: tuple[str, str], *,
              rebased: bool) -> str:
    """Undo a merge that failed after it began — `main` and the candidate to the commits in
    `was` — and say whether that happened. No signal cuts it short.

    Until the rebase is known done (`rebased`) the tree may hold edits git would have refused
    over, so it is reset only if its head moved.
    """
    main_was, branch_was = was
    with _uninterrupted():
        try:
            if git(repo, "rev-parse", "main") != main_was:
                git(repo, "reset", "--quiet", "--keep", main_was)
            if not rebased:
                git(tree, "rebase", "--abort", check=False)
            if rebased or git(tree, "rev-parse", "HEAD") != branch_was:
                git(tree, "reset", "--quiet", "--hard", branch_was)
            on = git(tree, "rev-parse", "--abbrev-ref", "HEAD")
            if on != branch:
                raise MergeRefused(f"the candidate tree has {on} checked out, not {branch}")
        except (MergeRefused, OSError) as stuck:
            return (f"and it could NOT be undone ({stuck}): compare main with origin/main, and "
                    f"the candidate with {branch_was[:12]}, before merging again")
    return (f"nothing landed: main is back at {main_was[:12]} and the candidate at "
            f"{branch_was[:12]}, so the same stamp can be merged again")


def _after_a_broken_push(repo: Path, broken: MergeRefused, pushed: str,
                         main_was: str) -> MergeRefused | None:
    """What a push that failed, ran out of time or was ended by a signal came to: the refusal to
    raise, or None when origin holds it and nothing ended the merge. Origin may have taken the
    push whatever git reported, so origin is asked. It does not hold the commit, and the merge is
    put back; it does, or gives no answer, and `main` stays.
    """
    with _uninterrupted():
        try:
            answered = _run_git(repo, ("fetch", "--quiet", "origin"), ASK_ORIGIN_S)[0] == 0
        except MergeRefused:
            answered = False
        if _holds(repo, pushed, "origin/main"):
            return NotPutBack(f"{broken}, and the release LANDED: origin's main holds "
                              f"{pushed[:12]}, and so does local main"
                              ) if isinstance(broken, Interrupted) else None
    if answered:
        if not isinstance(broken, Interrupted | OutOfTime):
            return broken   # git ended it by itself, so nothing of it is still on its way
        return MergeRefused(f"{broken}. Origin, asked after the push had ended, does not hold "
                            f"{pushed[:12]}; a push it had already received can still finish "
                            f"there, so read origin's main before merging again")
    return NotPutBack(
        f"{broken}, and whether the push reached origin is UNKNOWN: origin did not answer. Nothing "
        f"was undone: local main and the candidate are at {pushed[:12]}. Read origin's main "
        f"(`git fetch origin`, then `git rev-parse origin/main`): if it holds {pushed[:12]} the "
        f"release landed; if not, `git push origin main` lands it, and `git reset --keep "
        f"{main_was[:12]}` in the main checkout takes it back")


def _push(repo: Path, main_was: str) -> None:
    """Push `main`; returning means origin holds it. A connection can drop after origin took
    the push, so a failure is believed only once origin, asked, does not hold what was pushed.
    """
    pushed = git(repo, "rev-parse", "main")
    try:
        git(repo, "push", "--quiet", "origin", "main")
    except MergeRefused as broken:
        if isinstance(broken, Interrupted) and not broken.cut_short:
            raise   # the push never started
        if refusal := _after_a_broken_push(repo, broken, pushed, main_was):
            raise refusal from None


def _land(repo: Path, tree: Path, branch: str, stamp: str, delta: dict) -> tuple[str, str, str]:
    """Rebase and number the candidate, fast-forward `main` to it and push: (version, main's
    commit, origin's). A failure on the way puts both branches back before it is reported.
    """
    was = git(repo, "rev-parse", "main"), git(repo, "rev-parse", branch)
    try:
        _rebase(tree)
    except Interrupted as cut:
        back = _put_back(repo, tree, branch, was, rebased=False)
        raise MergeRefused(f"{cut} — {back}") from None
    try:
        version = _candidate_version(repo, branch, was[0])
        _number(tree, version, stamp, delta)
        git(repo, "merge", "--ff-only", branch)
        _push(repo, was[0])
    except NotPutBack:
        raise
    except (MergeRefused, OSError) as failed:   # OSError: a version file that would not write
        back = _put_back(repo, tree, branch, was, rebased=True)
        raise MergeRefused(f"{failed} — {back}") from None
    with _uninterrupted():
        landed = git(repo, "rev-parse", "main")
        try:
            git(repo, "fetch", "--quiet", "origin")
        except MergeRefused as unread:
            raise NotPutBack(f"the release LANDED: origin took the push of {landed[:12]}, and "
                             f"only reading it back failed ({unread})") from None
        remote = git(repo, "rev-parse", "origin/main")
        held = _holds(repo, landed, remote)   # not equality: another push may be on top already
    if not held:
        raise MergeRefused(f"main is {landed} and origin/main is {remote}: the push did not "
                           f"land what was merged")
    if _STOP.due:
        raise NotPutBack(f"{_STOP.signal} came after the push, and the release LANDED: origin's "
                         f"main holds {landed[:12]}, and so does local main")
    return version, landed, remote


def merge(repo: Path, tree: Path, branch: str, stamp: str, *, dry_run: bool = False) -> dict:
    """Check, rebase, number, fast-forward, push and read `origin` back — under the lease.
    `dry_run` stops after the checks and changes nothing.
    """
    if tree.resolve() == repo.resolve():
        raise MergeRefused(
            f"the candidate tree and the main checkout are the same directory ({repo}): the "
            "rebase would rewrite main's own checkout and the fast-forward would merge a branch "
            "into the tree that already has it checked out — moving nothing while the push "
            "reports success. Build in a worktree (.audit-wt/<item>) and name it with --tree")
    # The stamp first: the cheapest refusal and the commonest, and it asks git nothing.
    verdict = gate_verdict(repo, stamp, tree)
    ahead, covered = _admit(repo, tree, branch, stamp, verdict)
    if dry_run:
        return {**ahead, "dry_run": True, "covered": covered}
    with leased():
        git(repo, "fetch", "--quiet", "origin")
        _in_step_with_origin(repo)
        ahead, covered = _admit(repo, tree, branch, stamp, verdict)
        version, landed, remote = _land(repo, tree, branch, stamp, ahead["delta"])
    served = _DECLARED.search((repo / VERSION_FILE).read_text(encoding="utf-8"))
    delta = ahead["delta"]
    return {**ahead, "version": version, "commit": landed, "origin": remote,
            "served_version": served.group(1) if served else None,
            "delta": {"kind": delta["kind"], "files": delta["files"], "owes": delta["owes"]},
            "gate_stamp": stamp, "covered": covered}


def main(argv: list[str] | None = None) -> int:
    """The CLI. `plan` reads; `merge` writes; both print JSON when asked to."""
    parser = argparse.ArgumentParser(
        description=(__doc__ or "").splitlines()[0],
        epilog="The push carries the landed commit and whatever local main already held below "
               "it. A merge that fails, or is ended by SIGTERM, SIGHUP or SIGINT, exits 1 and "
               "says whether main and the branch were put back, the release LANDED, or that is "
               "UNKNOWN: then read origin's main. After a SIGKILL nothing was put back.")
    parser.add_argument("verb", choices=("plan", "merge"))
    parser.add_argument("--repo", type=Path, default=None,
                        help="the MAIN checkout (default: derived from git's own common dir, so "
                             "running this from inside a candidate's worktree still merges into "
                             "the main checkout rather than into that worktree)")
    parser.add_argument("--tree", type=Path, help="the candidate's worktree (default: the "
                                                  "directory this was invoked from)")
    parser.add_argument("--branch", required=True)
    parser.add_argument("--gate-stamp", help="the green stamp covering the merged bytes")
    parser.add_argument("--dry-run", action="store_true",
                        help="merge: run every check and report, changing nothing")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.verb == "merge" and not args.gate_stamp:
        parser.error("merge needs --gate-stamp: the lease is for green candidates only")
    with _answering_signals():
        return _run(args)


def _run(args: argparse.Namespace) -> int:
    """Run the parsed call and print what it came to: the exit code."""
    try:
        tree = (args.tree or Path.cwd()).resolve()
        repo = (args.repo or main_worktree(tree)).resolve()
        out = (plan(repo, tree, args.branch) if args.verb == "plan" else
               merge(repo, tree, args.branch, args.gate_stamp, dry_run=args.dry_run))
    except Interrupted as cut:
        # One that reached the steps that move something arrives as the refusal saying what
        # was undone.
        print(f"merge-to-main: {cut} — nothing had moved: main and the candidate are as they "
              f"were", file=sys.stderr)
        return 1
    except MergeRefused as refused:
        print(f"merge-to-main: {refused}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=2) if args.json else
          f"{args.verb}: {out.get('version')} · delta {out['delta']['kind']} · "
          f"owes {out['delta']['owes']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
