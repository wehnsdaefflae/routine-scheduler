"""candidate_gate — run the release gate, or one of its parts, against an explicit tree.
usage: candidate_gate ROOT release [--from quality|fast|ui] [--detach] [--python BIN]
                                   [--lock-wait S]
       candidate_gate ROOT status --stamp STAMP [--wait SECONDS]
       candidate_gate ROOT quality
       candidate_gate ROOT tests [--detach] [--red-first] [--deadline S] [--lock-wait S]
                                 [PYTEST_ARGS ...]

modes:    quality is ruff + mypy; tests is one pytest selection; release is quality → fast →
          the browser suite, plus ONE serial re-run of what a stage failed. Every pytest runs
          under `flock /tmp/rsched-gates.lock`, which every gate and test run on the box shares.
--lock-wait is how long release and tests BLOCK for that lock before giving up (default 30).
          A detached release gate holds it for about half an hour, so a caller that would
          otherwise poll passes a long wait with `background: true` and pays one turn. It
          travels into a `--detach`ed child, which is the process that actually competes.
--detach  works in release AND tests mode (the two that can outlast a `script` action); both
          print a STAMP at once and are polled with the SAME `status --stamp` call. It is
          REFUSED in quality and status mode rather than silently ignored.
--wait    is status mode's BLOCKING poll: sleep until the verdict file appears, up to SECONDS,
          then print and exit exactly as a bare poll would. A wait that ELAPSES without a
          verdict still prints `running` and exits 2 — waiting is not knowing.
identity: every verdict records the head commit it judged, the paths that were dirty, this
          script's own hash and the stages that ran. Commit and dirty paths are read BEFORE
          the first stage and again at the end, in release, quality and tests alike: a tree
          that moved meanwhile is `red`, because no stage judged the bytes it now holds.

verdicts: green (release) · flaky (releasable: a fast- or browser-stage failure that passed the
          gate's own serial re-run, OR a crashed xdist worker whose node another worker ran to
          a PASS in the same session — `crashed` and `crash_note` name the dead worker and the
          node) · red (a real failure — restore) · timeout (a stage ran out of clock, or its
          nodes reached no verdict anywhere, or pytest NEVER RAN — nothing is known, so re-run
          with `--from`. "Never ran" is the `invocation_error` case: a bad path or flag (pytest
          exit 4/5), or the shared lock still held at the ceiling; `--lock-wait S` blocks for a
          busy box instead) · unavailable (a stage could not run at all for want of a
          credential or a container — also nothing known; never confused with red).
          GREEN AND FLAKY BOTH MEAN EVERY STAGE RAN, browser suite included: a cleared flake
          continues the stage loop. Only red, timeout and unavailable leave early, and each
          names the stage it stopped at.
          · refused (release mode only, exit 1): an earlier red over THIS tree is unanswered
          and the paths it was given are still dirty. A red authorizes only the restore. The
          payload names `red_stamp` and `still_dirty`; the way through is cheap: restore those
          paths, run `candidate_gate ROOT quality` (it witnesses the restore and writes the
          marker), then re-apply and arm again. Nothing to restore, a red that recorded no
          diff, or a tree git cannot read all fall OPEN — the check never refuses on
          inference. A red over ANOTHER tree never refuses this one.
memory:   every stage verdict carries a `memory` block. An ALARM RESTS ON `held_pct_of_limit`
          (anon + swapped-out pages: what dropping cache cannot free) and on `ceiling_events`
          (reclaim-at-limit events counted during the stage), NOT on `peak_pct_of_limit`,
          which counts the reclaimable page cache the kernel fills to the limit by design and
          so reads 96-100% on a healthy stage. `oom_kill` is the one reading that states what
          happened. The verdict repeats this in `alarm_rests_on`; the full per-stage row,
          including `held_peak_bytes`, stays in `.gate-evidence/memory-peaks.jsonl`.
exit:     0 release · 1 restore (red, or refused for an unrestored red) · 2 unfinished
          (timeout, unavailable, or a `status` poll that found the gate still running) ·
          3 bad call shape. 2 is never an invocation error: a poll in progress is not a usage
          mistake.
child-safe: a CHILD run holds no `shell` action, so it drives this script through the
          `pytest-run` util: `gu pytest-run --json --cmd "python3
          <checkout>/deploy/gate/candidate_gate.py <tree> tests -q -n 0 <paths>
          -p no:rerunfailures -W ignore::pytest.PytestConfigWarning"`. `--json` is required
          there or the output clips to a bare verdict. The two pytest flags are not optional
          in a child: its sandbox denies the rerun plugin's status-socket bind, so pytest exits
          3 before collection. They cost the rerun shield, so a real flake reads as a failure
          there and wants one serial re-run.
"""
import argparse
import contextlib
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

#: The interpreter every stage runs under: the image's baked venv, built from the committed
#: lock. A candidate that CHANGES the lock points `--python` at the venv it synced, or the gate
#: tests the packages that were not upgraded.
PYTHON = '/opt/rsched-venv/bin/python'
#: An ATTACHED gate must fit inside one `script` action (capped at 1800 s) with room to write
#: its verdict. Past this it reports `timeout`, never red: an unfinished suite is not a failing one.
RELEASE_DEADLINE = 1680
#: A DETACHED gate outlives the call that started it, so it is bounded by the work: the browser
#: suite alone needs longer than a whole attached gate may last.
DETACHED_DEADLINE = 5400
#: The least time a browser stage needs to have any chance of finishing. With less, the gate
#: refuses up front and names the way to run it, instead of buying a `timeout` with 20 minutes.
UI_SERIAL_FLOOR_S = 2100
#: The longest ONE stage may test, whatever budget is left: a stage wedged on a single node
#: would otherwise hold the gate lock for the whole detached deadline. It clears the slowest
#: healthy stage with room, and a stage ended by it still reports what its ledger holds.
STAGE_CEILING_S = 1800
#: The longest prelude a stage may be granted. `tests/support/memgate.py`'s memory wait is the
#: prelude's largest term; a session still not testing after it is waiting on something this
#: gate should report rather than fund.
MEM_WAIT_CEILING_S = 1200
#: How often the stage watcher looks for the first test `start` row during the prelude.
_TEST_START_POLL_S = 5
#: A serial re-run tells a load flake from a real failure. More distinct failures than this is
#: a broken candidate, and re-running it only spends the deadline.
MAX_RERUN = 25
#: The pytest selection each stage's serial re-run uses: each stage re-runs ITS OWN failures.
#: `quality` is absent on purpose — a lint failure is deterministic, so a re-run could only
#: launder a real red.
RERUN_MARKER = {'fast': (), 'ui': ('-m', 'ui')}
#: The preflight's exit code for "no browser credential, or no container to run in". It yields
#: `unavailable`, never `red`: a stage that never ran says nothing about the candidate.
MISSING_CREDENTIAL = 77
STAGES = ('quality', 'fast', 'ui')
#: The one lock every gate and every ad-hoc test run on this box serializes on.
GATE_LOCK = '/tmp/rsched-gates.lock'  # noqa: S108 — a box-wide lock, not temp-file handling
#: The default ceiling on the wait for it. `flock -w N` exits 1 WITHOUT running the command
#: when the lock is still held — the exit a failing suite gives — so `_not_a_red` tells the two
#: apart by the empty log.
_LOCK_WAIT_S = 30
#: The exit code of each verdict that has one of its own; every other verdict is 2, unfinished.
_EXIT = {'green': 0, 'flaky': 0, 'red': 1}
#: Seconds one git call may run, and how long one out of time gets to exit on SIGTERM.
_GIT_TIMEOUT_S = 60
_TERM_GRACE_S = 10


def _git(root, *args):
    """The stdout of one git call in `root`, or None when git cannot answer.

    Git runs in a process group of its own and never takes the index lock for a read. One out
    of time is ended with SIGTERM, which lets it remove its lock files; SIGKILL is only for
    whatever is still there after the grace.
    """
    try:
        with subprocess.Popen(['git', '-C', str(root), *args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              env=dict(os.environ, GIT_OPTIONAL_LOCKS='0'),
                              start_new_session=True) as proc:
            try:
                out, _err = proc.communicate(timeout=_GIT_TIMEOUT_S)
            except BaseException:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=_TERM_GRACE_S)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                raise
    except (OSError, subprocess.SubprocessError):
        return None
    return out if proc.returncode == 0 else None


def _main_checkout():
    """The repository's MAIN checkout, whichever copy of this script is running.

    A candidate's worktree holds its own copy of `deploy/gate/`, and two things must be the
    same whichever copy is called: the evidence dir, which `deploy/merge-to-main.py` reads
    under the main checkout, and the browser-stage client, whose runner is the main checkout's.
    Git's common dir is the one directory every worktree shares, so its parent is the main
    checkout; where git cannot say, the checkout this file sits in stands in.
    """
    here = Path(__file__).resolve()
    common = (_git(here.parent, 'rev-parse', '--path-format=absolute', '--git-common-dir')
              or '').strip()
    return Path(common).parent if common else here.parents[2]


CHECKOUT = _main_checkout()
#: The client that hands a browser selection to the `uitest` container and streams it back, so
#: the lock, the log, the exit code and a SIGTERM behave as if the suite ran here. The browser
#: stage never runs in the engine container: its browsers would share the daemon's memory
#: cgroup, and the kernel takes the daemon. It is the MAIN checkout's copy whatever tree is
#: under test — client and runner are one protocol, and the runner is the main checkout's.
UITEST_SUBMIT = str(CHECKOUT / 'deploy' / 'uitest' / 'submit.py')
#: The pytest plugin every gated invocation loads (`-p gate_progress`). It lives beside this
#: script and a browser job carries it along, so the container loads the copy this gate does.
GATE_PROGRESS = Path(__file__).resolve().parent / 'gate_progress.py'
#: Named in every attached-browser refusal: a wedged sidecar is a sidecar problem, never a
#: candidate problem.
SIDECAR_WEDGED = ('browser sidecar {endpoint} is wedged — it accepts TCP but never attaches '
                  'over CDP. Restart the compose `chrome` service '
                  '(docker compose restart chrome).')


# ---- evidence -----------------------------------------------------------------------------

#: How many gate STAMPS keep their evidence. Older stamps are pruned whole, so a kept stamp
#: always has its full set (log + progress + result).
EVIDENCE_KEEP_STAMPS = int(os.environ.get('AUDIT_GATE_EVIDENCE_KEEP', '40'))
#: Where evidence lands unless `AUDIT_GATE_EVIDENCE` names another dir: ONE directory for every
#: tree on the box, under the main checkout, where `deploy/merge-to-main.py` reads a stamp back.
DEFAULT_EVIDENCE = CHECKOUT / '.audit-wt' / '.gate-evidence'


def _stamp_of(name):
    """The stamp prefix of an evidence filename, or '' when it does not carry one. Every
    evidence file is `<stamp>[-<label>].<kind>` and the stamp begins with a monotonic integer,
    which is what lets retention drop a gate's whole evidence set at once.
    """
    head = name.split('-', 1)[0].split('.', 1)[0]
    return head if head.isdigit() else ''


def _prune_evidence(evidence, keep=None):
    """Keep the newest `keep` stamps' evidence and delete older stamps whole; returns the
    stamps removed. Pruned at WRITE time, so no separate sweep has to remember, and it never
    raises into a gate: losing old logs must not fail the run that is producing new ones.
    """
    keep = EVIDENCE_KEEP_STAMPS if keep is None else keep
    if keep <= 0:
        return []
    try:
        by_stamp = {}
        for path in evidence.iterdir():
            if not path.is_file():
                continue
            stamp = _stamp_of(path.name)
            if stamp:
                by_stamp.setdefault(stamp, []).append(path)
    except OSError:
        return []
    # Numeric order, so a shorter or longer stamp cannot jump the queue.
    doomed = sorted(by_stamp, key=int)[:-keep] if len(by_stamp) > keep else []
    removed = []
    for stamp in doomed:
        for path in by_stamp[stamp]:
            try:
                path.unlink()
            except OSError:
                continue
        removed.append(stamp)
    return removed


def _evidence_dir():
    """The evidence directory, created and pruned. Never inside the tree under test, where it
    would dirty the candidate.
    """
    evidence = Path(os.environ.get('AUDIT_GATE_EVIDENCE', DEFAULT_EVIDENCE))
    try:
        evidence.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SystemExit(f'gate evidence dir {evidence} is not writable: {exc}') from exc
    _prune_evidence(evidence)
    return evidence


def _write_result(evidence, stamp, summary):
    """Write a gate's verdict file whole or not at all: `status` and the merge treat its
    existence as "this gate is finished", so a reader must never find half of one.
    """
    result = evidence / f'{stamp}.result.json'
    partial = evidence / f'{stamp}.result.json.partial'
    partial.write_text(json.dumps(summary, indent=2))
    partial.replace(result)


def _entry(stage, exit_code, *, timed_out=False, seconds=0, failed=(), unfinished=(), log=''):
    """A stage entry for something that is not a pytest run, in the shape `_pytest` returns."""
    return dict(stage=stage, exit_code=exit_code, timed_out=timed_out, seconds=seconds,
                failed=list(failed), unfinished=list(unfinished), log=log, progress='')


# ---- which bytes a verdict is about -------------------------------------------------------

def _tree_dirty(root):
    """Every path git reports modified or untracked in `root`, sorted — or None if git cannot
    say. This feeds refusals, and "the tree is clean" and "the tree could not be read" must
    never be the same answer.
    """
    out = _git(root, 'status', '--porcelain=v1')
    if out is None:
        return None
    return tuple(sorted(ln[3:].strip() for ln in out.splitlines() if ln[3:].strip()))


def _tree_commit(root):
    """The HEAD commit of `root`, or None (never a guess) if git cannot say. A verdict that
    names no commit identifies a tree only by path, and a path's content moves.
    """
    return (_git(root, 'rev-parse', 'HEAD') or '').strip() or None


def _script_identity():
    """This gate script's own path and content hash. Every worktree holds a copy, so the hash
    is what lets the merge accept only a verdict written by the copy `main` holds.
    """
    me = Path(__file__).resolve()
    try:
        digest = hashlib.sha256(me.read_bytes()).hexdigest()
    except OSError:
        digest = None
    return {'path': str(me), 'sha256': digest}


def _identity(root):
    """WHICH BYTES a verdict is about: the head, the dirty paths and this script. Read BEFORE
    the stages and recorded as read; `dirty` is None, not `()`, when git cannot say.
    """
    return {'commit': _tree_commit(root), 'dirty': _tree_dirty(root),
            'gate_script': _script_identity()}


def _identity_moved(before, after):
    """What changed under the gate while it ran, as one sentence, or '' if nothing did. A
    commit made mid-gate, an edit, or a tree that became unreadable all mean the stages did
    not judge the bytes the tree now holds.
    """
    if before['commit'] != after['commit']:
        return (f'the tree moved under the gate: {before["commit"]} when it started, '
                f'{after["commit"]} when it ended — nothing was gated whole')
    was, now = (None if d is None else list(d) for d in (before['dirty'], after['dirty']))
    if was != now:
        was, now = ('unreadable' if d is None else d for d in (was, now))
        return (f'the working tree changed under the gate: {was} when it started, '
                f'{now} when it ended — nothing was gated whole')
    return ''


# ---- the restore rule ---------------------------------------------------------------------

def _open_reds(evidence, root):
    """Every RED verdict over THIS tree since its newest green release, newest first, as
    (stamp, summary) pairs — release, tests and quality alike.

    Keyed on `root` because one evidence dir serves every tree on the box, and a red over one
    tree may never refuse a gate over another. A `deliberate` red (`tests --red-first`) is a
    proof that was meant to fail and arms nothing. A green release ends the window: what it
    judged, it judged whole.
    """
    found = []
    for path in evidence.glob('*.result.json'):
        stamp = _stamp_of(path.name)
        if not stamp:
            continue
        try:
            summary = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if str(summary.get('root') or '') == str(root):
            found.append((int(stamp), stamp, summary))
    reds = []
    for _, stamp, summary in sorted(found, reverse=True):
        if summary.get('mode') == 'release' and summary.get('verdict') in ('green', 'flaky'):
            break
        if summary.get('verdict') == 'red' and not summary.get('deliberate'):
            reds.append((stamp, summary))
    return reds


def _restore_gate(evidence, root):
    """Refuse a release arming over a tree whose last red diff is STILL THERE; None = allowed.

    A red authorizes only the restore, and the gate is the one thing that sees every arming.
    No inspection of a final tree can tell "restored, then re-applied" from "fixed forward in
    place", so the evidence is this gate's OWN observation: a red records the paths it was
    given, and a marker is written the first time any later call sees them clean. The way
    through is therefore one cheap call in the loop:
        red → restore the paths → `candidate_gate ROOT quality` → re-apply → arm.
    """
    for stamp, summary in _open_reds(evidence, root):
        if refusal := _unrestored(evidence, root, stamp, summary):
            return refusal
    return None


def _unrestored(evidence, root, stamp, summary):
    """The refusal ONE red owes while its diff is still in the tree, else None (and the
    restore marker written the first time its paths are seen clean).
    """
    if any(stage.get('invocation_error') for stage in summary.get('stages') or []):
        # A red whose pytest never RAN examined no tree, so it authorizes no restore.
        print(f'NOTE: gate {stamp} recorded `red` but its own result says pytest never ran '
              f'(invocation_error) — nothing was examined, so no restore is owed', file=sys.stderr)
        return None
    if (evidence / f'{stamp}.restored.json').exists():
        return None
    red_dirty = set(summary.get('dirty') or ())
    if not red_dirty:
        # No recorded diff, so nothing to compare: fall open on absent evidence.
        return None
    current = _tree_dirty(root)
    if current is None:
        print(f'NOTE: gate {stamp} was red and git cannot read {root} — the restore check is '
              f'falling OPEN rather than refusing on a tree it cannot see', file=sys.stderr)
        return None
    still = sorted(red_dirty & set(current))
    if not still:
        (evidence / f'{stamp}.restored.json').write_text(json.dumps(
            {'cleared_red': stamp, 'root': str(root), 'ts': time.time(),
             'restored_paths': sorted(red_dirty)}, indent=2))
        return None
    return dict(verdict='refused', refused=(
        f'gate {stamp} over this tree was RED and its diff is still here: a red authorizes '
        f'only the restore. Restore these paths, run `candidate_gate {root} quality` so the '
        f'restore is witnessed, then re-apply and arm again.'),
        red_stamp=stamp, root=str(root), still_dirty=still,
        red_failures=(summary.get('real_failures')
                      or [f for stage in summary.get('stages') or []
                          for f in stage.get('failed') or []]))


# ---- the environment a stage runs in ------------------------------------------------------

#: The longest temp root a stage may run under. A unix socket path is capped at 108 bytes, and
#: the suite builds its sockets under pytest's per-test directory, so a long root reds tests the
#: candidate never touched. MEASURED 2027-01-02 by bisection over the three guest-machine files
#: (`test_machine_guest_supervisor`, `_screens`, `_agent` — 103 tests, the deepest socket paths
#: in the suite): every root of 21 to 24 characters passed all 103, a 25-character root failed
#: 11, and a 43-character one failed 62 across the release gate with 59 `AF_UNIX path too long`.
#: The bound is the measured edge, NOT a margin below 108: pytest's own
#: `pytest-of-<user>/pytest-<n>/popen-gw<k>/<test-name>` suffix takes most of the budget.
TEMP_ROOT_MAX = 24
#: Where the suite's temp tree goes, in order of preference: the first one short enough and
#: writable wins. `/tmp` is the normal answer; a caller whose sandbox closed `/tmp` — every
#: routine run since 2.28.0 — still gets a root of its own under the home cache rather than the
#: caller's own `TMPDIR`, which may lie deep inside a protected home. The cache name is as short
#: as it is because the whole expanded path has to fit `TEMP_ROOT_MAX`, and a caller whose own
#: HOME is itself nested spends that budget before this name is even appended.
TEMP_ROOT_CANDIDATES = ('/tmp/rsched-gate-tmp',  # noqa: S108 — the gate's own root, not a temp file
                        '~/.cache/rsg')


def _under_real_home(candidate):
    """`candidate` with a leading `~` resolved against the ACCOUNT's home, not `$HOME`.

    `Path.expanduser` reads `$HOME`, which a caller may have relocated — `_home_beside` does it
    to this gate's own stages — and a relocated home is by construction longer than the real one.
    MEASURED 2027-01-02: armed under a `$HOME` relocated two levels into the real one, `~/.cache/…`
    expanded to a 43-character root and the release gate red 62 tests, 59 of them
    `AF_UNIX path too long`. The account's own home is the one length this gate can count on.
    """
    text = str(candidate)
    if not text.startswith('~'):
        return Path(text)
    try:
        import pwd
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except Exception:       # no pwd (Windows) or no entry for this uid: `$HOME` is all there is
        return Path(text).expanduser()
    return home / text[1:].lstrip('/')


def _temp_root(candidates=TEMP_ROOT_CANDIDATES, limit=TEMP_ROOT_MAX):
    """A SHORT temp root of the gate's own for the suite it launches, or None when it could make
    none. Never the caller's `TMPDIR`: a gate armed from inside a routine run inherited a 41-byte
    path under the live routines home and judged the candidate on where the caller keeps its
    temporary files (F1121).

    The first candidate that is within `limit` characters and that this process can actually
    write wins, so the same gate works on the box and inside a sandbox that closed `/tmp`.
    """
    for candidate in candidates:
        path = _under_real_home(candidate)
        if len(str(path)) > limit:
            continue
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / '.writable'
            probe.touch()
            probe.unlink()
        except OSError:
            continue
        return path
    return None


def _home_beside(temp):
    """A HOME of the gate's own beside `temp`, or None when the real one already serves.

    Only when the temp root lies INSIDE the caller's home, which is where `_temp_root` has to
    put it on a box whose sandbox closed `/tmp`. The suite asserts that a bare `ServerConfig()`
    names no path under `~` (`test_bare_serverconfig_is_hermetic_under_pytest`) and asks Landlock
    to refuse a write under a home the run holds no root over (`tests/execution/test_script_api`),
    and both read `$HOME` — so a temp tree inside the home reds three tests the candidate never
    touched. MEASURED 2027-01-02 on the untouched served checkout: the three fail under
    `TMPDIR=~/.cache/gatetmp` and pass under the same TMPDIR with HOME beside it.

    Beside, never inside: the hermetic assertion is a substring test, so a home ABOVE the temp
    tree fails it just as the real one does.
    """
    home = Path('~').expanduser()
    if home not in temp.parents:
        return None
    beside = temp.parent / f'{temp.name}-home'
    try:
        beside.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return beside


def _env(root):
    """The environment every stage runs in: the tree's own `src/` first on the path, a short temp
    root of the gate's own, and the browser suite's bind address.

    The browser suite launches its own browser per worker unless `RSCHED_TEST_CDP` (with
    `BROWSER_CDP_TOKEN`) is exported to attach to the sidecar and watch the tests run. The
    token arrives through the environment only — a routine script declares it as a secret —
    so a missing credential presents as one (`_sidecar_preflight` names it), never as a red.

    The temp root is the gate's, never the caller's: see `_temp_root`. A gate that cannot make
    one says so on its own output and falls back to the caller's, which is the only state in
    which a red may be about the caller's temp path rather than the candidate.
    """
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(root / 'src'),
               str(Path(__file__).resolve().parent))), RSCHED_SKIP_DOCS_BUILD='1',
               PYTHONUNBUFFERED='1')
    if temp := _temp_root():
        env.update(dict.fromkeys(('TMPDIR', 'TEMP', 'TMP'), str(temp)))
        if home := _home_beside(temp):
            env['HOME'] = str(home)
    else:
        print(f'gate: no temp root of my own is writable within {TEMP_ROOT_MAX} characters '
              f'({", ".join(TEMP_ROOT_CANDIDATES)}) — the stages run under the caller\'s '
              f'TMPDIR, so a failure naming a temp path may be about this caller and not '
              f'about the candidate', file=sys.stderr, flush=True)
    if env.get('RSCHED_TEST_CDP'):
        env.setdefault('RSCHED_TEST_BIND', '172.30.7.2')
    else:
        env.setdefault('RSCHED_TEST_BIND', '127.0.0.1')
    return env


def _selects_browser(extra):
    """Does this pytest selection include the browser suite? `-m ui` and `-m ""` (everything)
    do; the default selection (`-m "not ui"` in addopts) does not.
    """
    return '-m' in extra and extra[extra.index('-m') + 1] in ('', 'ui')


def _uitest(env, extra):
    """The prefix that runs a browser selection in the `uitest` container, or [] to run here.
    ATTACHED mode stays here: its browser lives in the sidecar's own cgroup, and the `uitest`
    container is not on the sidecar's network.
    """
    if env.get('RSCHED_TEST_CDP') or not _selects_browser(extra):
        return []
    return [sys.executable, UITEST_SUBMIT, '--carry', str(GATE_PROGRESS), '--']


def _verify_tree(root, env, python):
    """Prove which src/ the interpreter loads: without the tree first on the path, `import
    rsched` resolves to the venv's editable install of the LIVE tree and the run tests main.
    The probe writes no bytecode: the gate reads the tree's state around its stages, and its
    own import must leave nothing in the tree it is about to judge.
    """
    probe = subprocess.run([python, '-B', '-c', 'import rsched; print(rsched.__file__)'],
                           cwd=root, env=env, capture_output=True, text=True, check=True)
    loaded = Path(probe.stdout.strip()).resolve()
    if not loaded.is_relative_to(root / 'src'):
        raise RuntimeError(f'wrong source loaded: {loaded}')
    return loaded


def _launch_preflight(root, env, evidence, stamp, python):
    """Prove the suite's own browser launches, where the browser stage will run it.

    The browser is acquired THE SUITE'S OWN WAY (`tests/support/browsersource.acquire`), which falls
    back to the newest installed build: a preflight that cannot start a browser the stage then
    starts fine is a false red, the one thing a preflight must never produce.
    """
    launch = ('import sys; sys.path.insert(0, "tests/support"); '
              'import browsersource; '
              'from playwright.sync_api import sync_playwright; '
              'p=sync_playwright().start(); '
              'b=browsersource.acquire(p, "the gate preflight"); '
              'c=b.new_context(); page=c.new_page(); '
              'page.set_content("<title>Gate preflight</title>"); '
              'assert page.title()=="Gate preflight"; '
              'c.close(); b.close(); p.stop(); '
              'print("Local browser preflight passed (no sidecar: the suite launches its '
              'own)")')
    probe = subprocess.run([*_uitest(env, ['-m', 'ui']), python, '-c', launch], cwd=root,
                           env=env, capture_output=True, text=True, timeout=120,
                           check=False)
    out = probe.stdout + probe.stderr
    (evidence / f'{stamp}.preflight.log').write_text(out)
    if probe.returncode == MISSING_CREDENTIAL:
        # The client's "no runner answered" shares this code ON PURPOSE: a browser stage with
        # no container to run in has said nothing about the candidate either.
        return MISSING_CREDENTIAL, (
            'browser stage UNAVAILABLE, not failed: the `uitest` container that runs it is '
            'not answering. Start it from the checkout: docker compose up -d uitest. '
            f"Quality and fast stages are unaffected.\n{out.strip()}")
    if probe.returncode:
        return probe.returncode, (
            'browser stage NOT STARTED: no local browser could be launched and no '
            'RSCHED_TEST_CDP was given to attach to one. Install one with '
            '`uv run playwright install chromium`, or export RSCHED_TEST_CDP to use the '
            f"sidecar.\n(full traceback: {evidence / f'{stamp}.preflight.log'})")
    return 0, out


def _attach_preflight(root, env, evidence, stamp, python):
    """Prove the sidecar serves one isolated context over CDP. A wedged sidecar answers
    /json/version while the attach never returns, so the failure is NAMED here and the
    traceback kept in the evidence file. A missing bearer is checked first: an unauthenticated
    connect reads as a connect failure, the word a real regression gets.
    """
    code = ('import os; from playwright.sync_api import sync_playwright; '
            'p=sync_playwright().start(); '
            'b=p.chromium.connect_over_cdp(os.environ["RSCHED_TEST_CDP"], timeout=15000, '
            'headers={"Authorization": "Bearer " + os.environ.get("BROWSER_CDP_TOKEN", "")}); '
            'c=b.new_context(); page=c.new_page(); '
            'page.set_content("<title>Gate preflight</title>"); '
            'assert page.title()=="Gate preflight"; '
            'c.close(); p.stop(); print("Sidecar isolated-context preflight passed")')
    if not env.get('BROWSER_CDP_TOKEN'):
        (evidence / f'{stamp}.preflight.log').write_text(
            'BROWSER_CDP_TOKEN is absent from this gate\'s environment, so the browser stage '
            'was never attempted.\n')
        return MISSING_CREDENTIAL, (
            'browser stage UNAVAILABLE, not failed: BROWSER_CDP_TOKEN is absent from this '
            'gate\'s environment, so the sidecar\'s bearer proxy would answer 401 and nothing '
            'would be learned about the candidate. A routine script that runs this gate '
            'declares the secret (`secrets: BROWSER_CDP_TOKEN`); if it is still missing, the '
            'routine has not been granted it — set it in the Secrets store. Quality and fast '
            'stages are unaffected.')
    checked = subprocess.run([python, '-c', code], cwd=root, env=env, capture_output=True,
                             text=True, timeout=45, check=False)
    raw = checked.stdout + checked.stderr
    (evidence / f'{stamp}.preflight.log').write_text(raw)
    if checked.returncode:
        return checked.returncode, (SIDECAR_WEDGED.format(endpoint=env['RSCHED_TEST_CDP'])
                                    + f"\n(full traceback: {evidence / f'{stamp}.preflight.log'})")
    return 0, raw


def _sidecar_preflight(root, env, evidence, stamp, python):
    """Prove ONE isolated browser context works before spending a browser stage on a browser
    that cannot serve it — whichever browser the stage will use. Returns (exit code, the text
    to print): a stage that cannot open a page says so in one line, not as a suite of
    tracebacks.
    """
    if env.get('RSCHED_TEST_CDP'):
        return _attach_preflight(root, env, evidence, stamp, python)
    return _launch_preflight(root, env, evidence, stamp, python)


# ---- the progress ledger ------------------------------------------------------------------

def _ledger_rows(path):
    """Every whole row of a progress ledger. `gate_progress.py` appends with no transaction,
    so a row cut off mid-write is absent evidence, never a crash; a missing file has no rows.
    """
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _progress(path):
    """Fold one stage's progress ledger into what the verdict is allowed to say about it.

    Returns `failed` (nodes a worker reported failing), `unfinished` (nodes started and never
    resolved ANYWHERE — nothing is known about them) and `crashed` (nodes whose worker died
    mid-test and which another worker then ran to a PASS in the same session), plus a `note`
    naming the dead worker in words.

    `crashed` is its own category because a dead xdist worker leaves a `start` with no
    `finish` and no report, pytest counts it as one failure and exits 1 — while no worker
    reported a failure. A pass recorded by a DIFFERENT worker is the whole evidence: it is
    this gate's own ledger, written by the process that ran the test.
    """
    active, failures, passed = set(), [], {}
    for row in _ledger_rows(path):
        key = (row['worker'], row.get('nodeid'))
        if row['event'] == 'start':
            active.add(key)
        elif row['event'] == 'finish':
            active.discard(key)
        elif row['event'] == 'report':
            if row.get('outcome') == 'failed':
                failures.append(row)
            elif row.get('outcome') == 'passed' and row.get('phase') == 'call':
                passed.setdefault(str(row.get('nodeid')), set()).add(row['worker'])
    resolved = {(worker, node) for worker, node in active
                if passed.get(str(node), set()) - {worker}}
    # Both pair lists are `[worker, node]` lists, which is also what they serialise to.
    folded = dict(failed=sorted({str(f.get('nodeid')) for f in failures if f.get('nodeid')}),
                  unfinished=sorted([worker, node] for worker, node in active - resolved),
                  crashed=sorted([worker, node] for worker, node in resolved))
    if resolved:
        folded['note'] = 'worker crashed: ' + '; '.join(
            f'{worker} died running {node}, which PASSED on '
            f'{"/".join(sorted(passed[str(node)] - {worker}))}'
            for worker, node in sorted(resolved))
    return folded


def _first_test_at(progress):
    """When this stage's FIRST test began, from the progress ledger, or None if none has. A
    `start` row is the only thing that means "the suite is running": before it a session may
    sit in the flock wait, in collection or in the memory wait. A browser stage's ledger is
    written to this same host path from inside its container, so one read serves every stage.
    """
    for row in _ledger_rows(progress):
        if row.get('event') == 'start' and row.get('time'):
            return float(row['time'])
    return None


# ---- the pytest children ------------------------------------------------------------------

#: PGIDs of the pytest children running right now. Each child gets a process group of its own,
#: which is what lets the deadline kill reap flock, pytest and every xdist worker at once — and
#: is also why a signal sent to THIS process's group misses them, so a terminated gate has to
#: take them along itself or they keep the gate lock.
_LIVE_GROUPS: set[int] = set()


def _reap_live_groups(signum, _frame):
    """Kill the pytest children this gate started, then die of the same signal, so a
    terminated gate does not report a clean exit. Installed in `main()` only, never at import:
    anything calling this in-process dies with it.
    """
    _kill_live_groups()
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def _kill_live_groups():
    """SIGTERM every tracked child group and forget it. A pid that is already gone is not an
    error: a stage that just finished races a signal arriving right after.
    """
    for pgid in list(_LIVE_GROUPS):
        try:
            os.killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    _LIVE_GROUPS.clear()


# ---- memory, sampled per stage ------------------------------------------------------------

#: Where a memory sample is read from, and the durable record it accumulates into. The record
#: is NOT stamp-prefixed, so `_prune_evidence` leaves it alone across the stamp window.
CGROUP = Path('/sys/fs/cgroup')
MEMORY_PEAKS = 'memory-peaks.jsonl'
#: Said in the verdict itself, beside the figures, because the MISLEADING figure is the one a
#: reader meets first and has already cost one wrong alarm.
ALARM_RESTS_ON = ('held_pct_of_limit (anon+swap) and ceiling_events (reclaim at the limit); '
                  'peak_pct_of_limit counts reclaimable page cache and reads 96-100% on a '
                  'healthy stage')
#: Sampling interval: tens to hundreds of samples per stage, and never competing with the suite.
MEMORY_SAMPLE_S = 2.0


def _cgroup_int(name):
    """One cgroup v2 number, or None when it cannot be read (a v1 host, a sandbox, 'max')."""
    try:
        raw = (CGROUP / name).read_text(encoding='utf-8').strip()
    except (OSError, ValueError):
        return None
    try:
        return int(raw)
    except ValueError:                 # 'max' on an unlimited cgroup
        return None


def _held_bytes():
    """What this cgroup HOLDS that dropping cache cannot free: `anon` plus swapped-out pages,
    or None when unreadable.

    `memory.current` counts the page cache too, which the kernel fills to the limit and then
    reclaims, so a stage near 100% of `memory.max` is the ordinary shape of a busy cgroup.
    Neither share predicts an OOM — reclaim fails earlier on a host out of swap — so
    `_cgroup_events`'s `oom_kill` is the one counter that states what happened.
    """
    try:
        for line in (CGROUP / 'memory.stat').read_text(encoding='utf-8').splitlines():
            key, _, value = line.partition(' ')
            if key == 'anon' and value.strip().isdigit():
                return int(value) + (_cgroup_int('memory.swap.current') or 0)
    except OSError:
        return None
    return None


def _cgroup_events():
    """`memory.events` as a dict, or {} — the pressure counters, NOT an OOM verdict.

    Sampled DURING a stage the counters are live. They can never establish that no OOM
    happened: a container restart starts a fresh cgroup, and a kill that ended the previous
    container is recorded in the cgroup that died. Only the HOST's kernel log can.
    """
    out = {}
    try:
        for line in (CGROUP / 'memory.events').read_text(encoding='utf-8').splitlines():
            key, _, value = line.partition(' ')
            if key and value.strip().isdigit():
                out[key] = int(value)
    except OSError:
        return {}
    return out


class _MemoryWatch:
    """Samples the ENGINE container's memory cgroup while one stage runs. Best-effort, always.

    `quality` and `fast` run in this container, so these numbers are theirs. The `ui` stage
    runs in the `uitest` container, whose cgroup a process here cannot read — so a `ui` row
    describes the gate's own client, and `covers_stage_work` records that rather than leaving
    it to be inferred from a number that looks fine.

    It NEVER raises into a gate: instrumentation beside a test run may cost the sample, never
    the run. Every read is guarded and the thread is a daemon.
    """

    def __init__(self, label):
        self.label = label
        self.peak = 0
        self.held_peak = 0
        self.samples = 0
        self.limit = _cgroup_int('memory.max')
        self.start_events = _cgroup_events()
        self._stop = threading.Event()
        self._thread = None

    def _loop(self):
        while not self._stop.is_set():
            current = _cgroup_int('memory.current')
            if current is not None:
                self.samples += 1
                self.peak = max(self.peak, current)
                self.held_peak = max(self.held_peak, _held_bytes() or 0)
            self._stop.wait(MEMORY_SAMPLE_S)

    def start(self):
        if _cgroup_int('memory.current') is None:    # no cgroup v2 here: record nothing
            return self
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name=f'mem-{self.label}')
        self._thread.start()
        return self

    def finish(self, seconds):
        """Stop sampling and return the row, or {} when nothing could be read."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=MEMORY_SAMPLE_S * 2)
        if not self.samples:
            return {}
        end_events = _cgroup_events()
        # `cgroup_peak_bytes` is the kernel's high-water mark since the container started, so
        # it is reported BESIDE the sampled peak, which is this stage's own.
        row = {'stage': self.label, 'scope': 'engine-container',
               'covers_stage_work': self.label != 'ui',
               'peak_bytes': self.peak, 'samples': self.samples,
               'seconds': seconds, 'cgroup_peak_bytes': _cgroup_int('memory.peak'),
               'limit_bytes': self.limit}
        if self.limit:
            row['peak_pct_of_limit'] = round(100.0 * self.peak / self.limit, 1)
        # The held share, absent when `memory.stat` could not be read — never a zero.
        if self.held_peak:
            row['held_peak_bytes'] = self.held_peak
            if self.limit:
                row['held_pct_of_limit'] = round(100.0 * self.held_peak / self.limit, 1)
        pressure = {k: end_events[k] - self.start_events.get(k, 0)
                    for k in ('high', 'max', 'oom', 'oom_kill')
                    if k in end_events and end_events[k] - self.start_events.get(k, 0) > 0}
        if pressure:
            row['events_during_stage'] = pressure
        return row


def selection_key(extra):
    """What RAN, as one short key: the paths, the marker expression and the worker count —
    the three terms that change what a selection holds. Keyed this way each selection has its
    own distribution; a digest keeps a whole-suite call's paths out of the row.
    """
    args = [str(a) for a in (extra or [])]
    marks, workers, paths = [], None, []
    index = 0
    while index < len(args):
        word = args[index]
        if word == '-m' and index + 1 < len(args):
            marks.append(args[index + 1])
            index += 2
            continue
        if word == '-n' and index + 1 < len(args):
            workers = args[index + 1]
            index += 2
            continue
        if not word.startswith('-'):
            paths.append(word)
        index += 1
    digest = hashlib.sha256('\n'.join(sorted(paths)).encode()).hexdigest()[:12] if paths else ''
    return {'selection': digest or 'whole-suite',
            'selection_paths': len(paths),
            'selection_marks': ' '.join(marks),
            'selection_workers': str(workers if workers is not None else 'auto')}


def _record_memory(evidence, stamp, row, selection=None):
    """Append one stage's memory row to the durable record. Never raises into a gate."""
    if not row:
        return
    try:
        with (evidence / MEMORY_PEAKS).open('a', encoding='utf-8') as fh:
            fh.write(json.dumps({'stamp': stamp, 'at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                                 **(selection or {}), **row}) + '\n')
    except OSError:
        return


def _memory_verdict(memory):
    """The part of a stage's memory row its verdict carries, with the LOAD-BEARING figures
    beside the misleading one a reader meets first.

    An alarm rests on `held_pct_of_limit` — anon plus swapped-out pages, what dropping cache
    cannot free — and on `ceiling_events`, the reclaim-at-limit count (`memory.events`'s `max`
    delta) that says the kernel was working to stay under the cap. `peak_pct_of_limit` counts
    the reclaimable page cache the kernel fills to the limit by design, so it reads 96-100% on
    a stage that never came near trouble; read on its own it has already produced one wrong
    alarm (R4365, where the held share was 45-54% across the same three stamps while the
    ceiling events went 0 → 87 → 1891). `alarm_rests_on` says so in the verdict, because the
    figures travel to readers who never open this file.

    `held_pct_of_limit` is absent, never zero, when `memory.stat` could not be read or the
    cgroup states no limit; `ceiling_events` is absent when no reclaim-at-limit event was
    counted during the stage. `oom_kill` stays what it was: the one reading that changes what
    the verdict MEANS.
    """
    carried = {k: memory[k] for k in ('peak_bytes', 'peak_pct_of_limit', 'held_pct_of_limit',
                                      'covers_stage_work') if k in memory}
    events = memory.get('events_during_stage') or {}
    if ceiling := events.get('max'):
        carried['ceiling_events'] = ceiling
    if killed := events.get('oom_kill'):
        carried['oom_kill'] = killed
    if carried:
        carried['alarm_rests_on'] = ALARM_RESTS_ON
    return carried


# ---- one stage ----------------------------------------------------------------------------

def _prelude(left, ceiling):
    """How long a stage may spend BEFORE its first test, out of the gate's own spare budget.

    A stage's testing deadline is `min(left, ceiling)`, so `left - ceiling` is time the gate
    holds that this stage's tests cannot use, and only that pays for the prelude: a gate with
    no spare grants none, which keeps an ATTACHED release inside the `script` action's cap.
    """
    return max(0, min(int(left) - int(ceiling), MEM_WAIT_CEILING_S))


def _await_tests(process, progress, deadline, grace):
    """Wait for the stage, giving it `deadline` seconds OF TESTING plus `grace` before them:
    (exit code, whether it was killed for time, when its first test began or None).

    The deadline exists to end a WEDGED suite, and time spent waiting for the lock or for
    memory is not that — so the clock starts at the first test the ledger records. `grace`
    bounds everything before it and is spent only while nothing has started.
    """
    hard = time.monotonic() + max(1, deadline) + max(0, grace)
    began = None
    while True:
        if began is None:
            began = _first_test_at(progress)
            if began is not None:
                hard = time.monotonic() + max(1, deadline)
        left = hard - time.monotonic()
        if left <= 0:
            break
        try:
            code = process.wait(timeout=min(left, _TEST_START_POLL_S))
        except subprocess.TimeoutExpired:
            continue
        # One last read: a stage can finish INSIDE a poll interval, and None has to mean
        # "no test ever started".
        return code, False, (began if began is not None else _first_test_at(progress))
    os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
    return 124, True, began


def _pytest(root, env, evidence, stamp, label, deadline, extra, python, lock_wait=None,
            prelude=0):
    """One pytest invocation under the shared gate lock. Returns a stage verdict dict.

    The lock serializes gates against every other test invocation on this box: several xdist
    workers plus a second concurrent gate is an out-of-memory kill.

    `deadline` is seconds OF TESTING and `prelude` bounds everything before the first test.
    `lock_wait` is the flock ceiling (default `_LOCK_WAIT_S`); it is added to the prelude,
    never to the testing deadline, and it is the number `_not_a_red` quotes. The stage's
    `seconds` measures the WHOLE invocation; `tests_began_after_s` names the split, None
    meaning no test ever started.
    """
    wait_s = int(_LOCK_WAIT_S if lock_wait is None else lock_wait)
    progress = evidence / f'{stamp}-{label}.progress.jsonl'
    env = dict(env, AUDIT_GATE_PROGRESS=str(progress))
    log_path = evidence / f'{stamp}-{label}.log'
    command = ['flock', '-w', str(wait_s), GATE_LOCK, *_uitest(env, extra),
               python, '-m', 'pytest', '-vv', '-p', 'no:cacheprovider',
               '-p', 'gate_progress', '-o', 'faulthandler_timeout=120',
               '--junitxml', str(evidence / f'{stamp}-{label}.xml'), *extra]
    started = time.monotonic()
    watch = _MemoryWatch(label).start()
    with log_path.open('w', encoding='utf-8') as log:
        process = subprocess.Popen(command, cwd=root, env=env, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        _LIVE_GROUPS.add(process.pid)
        code, timed_out, began = _await_tests(process, progress, int(deadline),
                                              int(prelude or 0) + wait_s)
    _LIVE_GROUPS.discard(process.pid)
    folded = _progress(progress)
    elapsed = round(time.monotonic() - started, 1)
    memory = watch.finish(elapsed)
    _record_memory(evidence, stamp, memory, selection_key(extra))
    verdict = dict(stage=label, exit_code=code, timed_out=timed_out,
                   seconds=elapsed,
                   unfinished=folded['unfinished'], log=str(log_path),
                   progress=str(progress), failed=folded['failed'],
                   crashed=folded['crashed'])
    verdict['tests_began_after_s'] = (round(began - (time.time() - elapsed), 1)
                                      if began else None)
    if memory:
        verdict['memory'] = _memory_verdict(memory)
    if note := folded.get('note'):
        verdict['crash_note'] = note
    # Said in words beside the crash note, because that is the line a reader reaches for first.
    if killed := (verdict.get('memory') or {}).get('oom_kill'):
        oom = (f'the kernel OOM-killed {killed} process(es) in this stage: a dead worker here is '
               f'the host running out of memory, not the candidate failing')
        verdict['crash_note'] = f'{verdict["crash_note"]} | {oom}' if folded.get('note') else oom
    if problem := _not_a_red(code, verdict['failed'], log_path, wait_s):
        verdict['invocation_error'] = problem
    return verdict


#: pytest's own exit codes for "I could not run what you asked", as opposed to "it failed".
#: Each arrives as a non-zero exit with an EMPTY failure list, which reads exactly like a red
#: whose output was lost.
_NOT_RED = {3: 'pytest raised an INTERNAL error (exit 3) — it never ran your tests',
            4: 'pytest usage error (exit 4) — a test path that does not exist, or a bad flag',
            5: 'pytest collected NO tests (exit 5) — the selection matched nothing'}

#: pytest's exit code for a session that stopped before its end, by a signal or by the suite's own
#: decision that one failure is enough (the policy checks end the session they fail in).
INTERRUPTED = 2

#: An exit 3 a CHILD run hits and a parent never does: the rerun plugin opens a status socket
#: and a child's sandbox denies the bind, so pytest dies before collection. Exit 3 is also the
#: shape of a memory-admission refusal, so the advice names the cause. Disabling the plugin
#: alone trips this repo's strict config on its own `reruns` key, so the filter travels too.
_BIND_DENIED = ('rerunfailures', 'ServerStatusDB', 'sock.bind', 'bind(')
_BIND_ADVICE = ('This is NOT a red and NOT a memory refusal: the rerun plugin could not open '
                'its status socket, which a CHILD run\'s sandbox denies and a parent allows. '
                'Append `-p no:rerunfailures -W ignore::pytest.PytestConfigWarning` (the '
                'second flag is needed too — pyproject\'s `reruns` key is then unknown). '
                'Nothing is narrowed by it: the selection runs without the rerun shield, so a '
                'real flake reads as a failure and wants one serial re-run.')


def _not_a_red(code, failed, log_path, lock_wait=None):
    """A one-line explanation when a non-zero exit is NOT a failing candidate, else ''.

    The reason is read from the log's own last words, because pytest names it precisely and
    the caller otherwise has an empty `failed` list and nothing to act on. `lock_wait` is the
    ceiling THIS invocation used, so the lock explanation quotes the number that gave up.
    """
    if code == 0 or failed:
        return ''
    try:
        empty_log = log_path.stat().st_size == 0
    except OSError:
        empty_log = False
    if code == 1 and empty_log:
        ceiling = int(_LOCK_WAIT_S if lock_wait is None else lock_wait)
        advice = ('This is NOT a red: wait for it and re-run.' if ceiling <= _LOCK_WAIT_S else
                  'This is NOT a red, and the ceiling was already raised — a gate has held the '
                  'lock for longer than that, so check it is alive before raising it again.')
        return (f'the gate lock was still held after {ceiling}s, so pytest never ran '
                f'(flock exit 1, empty log) — another gate is running on this box. {advice} '
                f'Pass --lock-wait S (with background: true) to BLOCK for the lock instead of '
                f'polling: one turn rather than one per {ceiling}s.')
    reason = _NOT_RED.get(code, '' if code in (1, 124) else
                          f'pytest exited {code} with no recorded failure')
    if not reason:
        return ''
    tail = ''
    body = ''
    try:
        body = log_path.read_text(encoding='utf-8')
        lines = [ln.strip() for ln in body.splitlines()
                 if ln.strip().startswith(('ERROR:', 'ERROR ', 'INTERNALERROR'))]
        tail = lines[-1] if lines else ''
    except OSError:
        pass
    if code == 3 and any(needle in body for needle in _BIND_DENIED):
        return f'{reason}. {tail} {_BIND_ADVICE}'.strip()
    return f'{reason}. {tail}'.strip() if tail else reason


def _quality(root, env, python):
    """The quality stage: ruff, then mypy, stopping at the first that fails.

    `--no-cache` is not a preference: ruff's cache is shared across every worktree on the box,
    so with it this stage reports whatever the box happens to hold rather than this tree.
    """
    started = time.monotonic()
    bin_dir = Path(python).parent
    for command in ([str(bin_dir / 'ruff'), 'check', '--no-cache'], [str(bin_dir / 'mypy')]):
        result = subprocess.run(command, cwd=root, env=env, check=False)
        if result.returncode:
            return _entry('quality', result.returncode, failed=[command[0]],
                          seconds=round(time.monotonic() - started, 1))
    return _entry('quality', 0, seconds=round(time.monotonic() - started, 1))


# ---- the release gate ---------------------------------------------------------------------

def _reselectable(nodeid):
    """Strip the parametrization suffix that pytest reports but cannot re-select on. The
    browser suite's failures come back as `…::test_x@browser`; handed back to pytest that is
    a usage error which runs nothing, and a re-run that ran nothing would clear the failure.
    """
    node, sep, _label = str(nodeid).rpartition('@')
    return node if sep and '::' in node else str(nodeid)


def _crash_only(stage):
    """True when a stage's non-zero exit is explained ENTIRELY by crashed workers.

    Strict on purpose: one real reported failure, or one node that reached no verdict anywhere,
    and the stage goes back down the ordinary ladder. A timeout is never crash-only either:
    the stage was cut off, so its ledger is incomplete by definition.
    """
    return bool(stage.get('crashed')) and not (stage['failed'] or stage['unfinished']
                                               or stage['timed_out'])


class _Gate:
    """One release gate's fixed inputs: the tree, where its evidence goes, and when it ends."""

    def __init__(self, root, env, evidence, stamp, python, lock_wait, budget):
        self.root, self.env, self.evidence, self.stamp = root, env, evidence, stamp
        self.python, self.lock_wait = python, lock_wait
        self.ends = time.monotonic() + budget

    def left(self):
        """Seconds of the gate's whole budget still unspent."""
        return self.ends - time.monotonic()

    def pytest(self, label, deadline, extra, prelude=0):
        """One pytest stage of this gate."""
        return _pytest(self.root, self.env, self.evidence, self.stamp, label, deadline, extra,
                       self.python, self.lock_wait, prelude=prelude)


def _browser_stage(gate, left):
    """Start the browser stage: (its entry, the verdict to leave with or None).

    Refused BEFORE it starts when the time left is under UI_SERIAL_FLOOR_S, and `unavailable`
    — never red — when it has no browser to run in: an absent credential says nothing about
    the candidate, so the earlier stages keep their results and the reader is told which
    stage never ran.
    """
    if left < UI_SERIAL_FLOOR_S:
        print(f'browser stage NOT STARTED: {int(left)}s left, and the serial suite '
              f'needs about {UI_SERIAL_FLOOR_S}s. Re-run the gate with --detach '
              f'(it outlives the action) or, if quality and fast are already green '
              f'on this tree, with --detach --from ui.', flush=True)
        return _entry('ui', 124, timed_out=True), 'timeout'
    code, text = _sidecar_preflight(gate.root, gate.env, gate.evidence, gate.stamp, gate.python)
    print(text, flush=True)
    log = str(gate.evidence / f'{gate.stamp}.preflight.log')
    if code == MISSING_CREDENTIAL:
        return _entry('ui-preflight', code, unfinished=['ui'], log=log), 'unavailable'
    if code:
        return _entry('ui-preflight', code, failed=['sidecar'], log=log), 'red'
    ui_left = gate.left()
    return gate.pytest('ui', min(ui_left, STAGE_CEILING_S), ['-m', 'ui', '--durations=15'],
                       prelude=_prelude(ui_left, STAGE_CEILING_S)), None


def _start_stage(gate, label, left):
    """Run one stage: (its entry, the verdict to leave with when it could not be started)."""
    if label == 'quality':
        return _quality(gate.root, gate.env, gate.python), None
    if label == 'fast':
        return gate.pytest('fast', min(left, STAGE_CEILING_S), ['--durations=15'],
                           prelude=_prelude(left, STAGE_CEILING_S)), None
    return _browser_stage(gate, left)


def _rerun_serially(gate, label, stage, stages, flaky, real):
    """Re-run a stage's failures serially and sort them: the verdict to leave with, or None.

    The serial re-run is the ONLY evidence allowed to downgrade a failure to a flake, so one
    that never ran the tests keeps the parallel stage's reds REAL. A failure that reproduces
    is the candidate's and ends the gate; a cleared flake lets the stage loop go on — unless
    pytest INTERRUPTED the stage at that failure, which leaves the rest of the suite without a
    verdict: `timeout`, because a flake is not evidence about tests that never ran.
    """
    rerun = gate.pytest(f'{label}-serial', gate.left(),
                        ['-n', '0', *RERUN_MARKER[label], '--durations=15',
                         *(_reselectable(n) for n in stage['failed'])])
    stages.append(rerun)
    if rerun['timed_out']:
        return 'timeout'
    if rerun.get('invocation_error'):
        real.extend(stage['failed'])
        return 'red'
    reproduced = [n for n in stage['failed'] if _reselectable(n) in rerun['failed']]
    real.extend(reproduced)
    flaky.extend(n for n in stage['failed'] if n not in reproduced)
    if reproduced:
        return 'red'
    if stage['exit_code'] == INTERRUPTED:
        print(f'{label}: the failure that ended the session early passes on its own, and the '
              f'rest of the suite never ran — re-run this stage (--from {label}).', flush=True)
        return 'timeout'
    return None


def _settle(gate, label, stage, stages, flaky, real):
    """Decide what a finished stage means: the verdict to leave the gate with, or None to go
    on to the next stage.

    An exit code that says nothing about the candidate never returns the word a regression
    returns: a crashed worker whose node passed elsewhere is a flake, and a stage whose pytest
    never ran, or whose nodes reached no verdict anywhere, is a `timeout`.
    """
    if stage['timed_out']:
        return 'timeout'
    if not stage['exit_code']:
        return None
    if _crash_only(stage):
        print(stage['crash_note'], flush=True)
        flaky.extend(node for _worker, node in stage['crashed'])
        return None
    if problem := stage.get('invocation_error'):
        print(f'{label}: {problem}', flush=True)
        return 'timeout'
    if not stage['failed'] and stage['unfinished']:
        print(f'{label}: exit {stage["exit_code"]} with no reported failure and '
              f'{len(stage["unfinished"])} node(s) left unresolved — re-run this stage '
              f'(--from {label}); nothing is known about the candidate from it.', flush=True)
        return 'timeout'
    if (label not in RERUN_MARKER or not stage['failed']
            or len(stage['failed']) > MAX_RERUN):
        return 'red'
    return _rerun_serially(gate, label, stage, stages, flaky, real)


def _release(root, env, evidence, stamp, first, budget, python, lock_wait=None):
    """Quality → fast → ui, with ONE serial re-run of whatever a stage FAILED, under one
    deadline: (verdict, stage entries, flaky nodes, real failures).

    Only the gate itself may call a failure flaky, which is why this is one call and not
    three. `budget` is the whole gate's wall clock. `green` and `flaky` are decided after the
    last stage, so both mean every stage ran; `red`, `timeout` and `unavailable` leave early.
    """
    gate = _Gate(root, env, evidence, stamp, python, lock_wait, budget)
    stages, flaky, real = [], [], []
    for label in STAGES[STAGES.index(first):]:
        left = gate.left()
        if left < 60:
            stages.append(_entry(label, 124, timed_out=True))
            return 'timeout', stages, flaky, real
        stage, leave = _start_stage(gate, label, left)
        stages.append(stage)
        leave = leave or _settle(gate, label, stage, stages, flaky, real)
        if leave:
            return leave, stages, flaky, real
    return ('flaky' if flaky else 'green'), stages, flaky, real


# ---- detaching and polling ----------------------------------------------------------------

#: The modes `--detach` can start. `quality` finishes inside one call and `status` is the poll
#: itself; a flag accepted and not honoured is worse than one refused.
DETACHABLE = ('release', 'tests')

#: How often a `status --wait` poll looks for the verdict file. The gate it waits on takes
#: minutes, so this trades a few seconds of latency for a near-idle wait.
_WAIT_POLL_S = 15.0


def _spawn_detached(root, evidence, stamp, first, python, mode='release', args=(),
                    lock_wait=None):
    """Re-run THIS script for the same tree in a session of its own and return the stamp at
    once. The child writes the same `<stamp>.result.json` the attached path does, so `status`
    reads one shape whichever way the gate was started.
    """
    command = [sys.executable, str(Path(__file__).resolve()), str(root), mode,
               '--stamp', stamp, '--python', python]
    if mode == 'release':
        command += ['--from', first, '--budget', str(DETACHED_DEADLINE)]
    # The CHILD competes for the lock, so a raised ceiling travels with it — before the pytest
    # passthrough, so a forwarded `-k` cannot swallow it.
    if lock_wait is not None and int(lock_wait) != _LOCK_WAIT_S:
        command += ['--lock-wait', str(int(lock_wait))]
    command += list(args)
    # The child holds its own copy of the log handle, so this one closes with the spawn.
    with (evidence / f'{stamp}.detached.log').open('w', encoding='utf-8') as log:
        subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                         cwd=root, env=dict(os.environ))
    return stamp


def _tests_verdict(stage):
    """Map a `tests` stage onto the gate's verdict vocabulary, so one `status` contract serves
    both modes. A tests run has no serial re-run behind it, so it may not call a reported
    FAILURE flaky; a stage that could not run is `timeout`, never red. A crashed worker needs
    no re-run to classify: the ledger already holds another worker's PASS for the node.
    """
    if _crash_only(stage):
        return 'flaky'
    if stage['timed_out'] or stage['unfinished']:
        return 'timeout'
    return 'red' if stage['exit_code'] else 'green'


def _status(evidence, stamp, wait=0):
    """Read a detached gate's verdict, or say what it is still doing. Exit codes match the
    attached gate: 0 release, 1 restore, 2 unfinished — `unavailable` and `timeout` both mean
    nothing is known, the opposite of 1.

    `wait` seconds BLOCKS for the verdict instead of answering about this instant. It changes
    no verdict and no exit code: an elapsed wait falls through to the running report.
    """
    result = evidence / f'{stamp}.result.json'
    if wait > 0:
        deadline = time.monotonic() + wait
        while not result.exists() and time.monotonic() < deadline:
            # Capped by the remaining wait, so a short `--wait` cannot overshoot.
            time.sleep(min(_WAIT_POLL_S, max(0.0, deadline - time.monotonic())))
    if result.exists():
        summary = json.loads(result.read_text())
        print(json.dumps(summary, indent=2), flush=True)
        return _EXIT.get(summary['verdict'], 2)
    print(json.dumps(_running(evidence, stamp), indent=2), flush=True)
    return 2


def _running(evidence, stamp):
    """What a gate with no verdict yet is doing: the stage it is in and the tests finished.

    The stage the gate is IN is the one whose LOG is newest: a log is opened when a stage
    starts, a progress file only once pytest reports a test. An empty log on that stage means
    pytest has not written a byte — it is waiting for the gate lock — so the report says so
    rather than letting the earlier stage's count read as progress.
    """
    seen = sorted(evidence.glob(f'{stamp}-*.progress.jsonl'), key=lambda f: f.stat().st_mtime)
    finished = sum(row.get('event') == 'finish' for ledger in seen for row in _ledger_rows(ledger))
    logs = sorted((p for p in evidence.glob(f'{stamp}-*.log')
                   if not p.name.endswith('.preflight.log')),
                  key=lambda f: f.stat().st_mtime)
    stage = (logs[-1].name.split('-')[-1].split('.')[0] if logs else
             seen[-1].name.split('-')[-1].split('.')[0] if seen else 'starting')
    report = dict(verdict='running', stamp=stamp, stage=stage, tests_finished=finished)
    if logs and not logs[-1].stat().st_size:
        report['blocked'] = ('this stage has produced no output yet — pytest is waiting for '
                             'the /tmp/rsched-gates.lock held by another gate or test run on '
                             'this box' + _lock_holder())
    return report


def _lock_holder():
    """`, held by pid N (<cmdline excerpt>)` for whoever holds the gate lock, or ''. Read from
    /proc alone and entirely best-effort: a waiter that cannot identify the holder still gets
    the sentence saying it is blocked.
    """
    try:
        target = Path(GATE_LOCK).stat()
    except OSError:
        return ''
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            for fd in (entry / 'fd').iterdir():
                info = fd.stat()
                if (info.st_dev, info.st_ino) != (target.st_dev, target.st_ino):
                    continue
                cmd = (entry / 'cmdline').read_bytes().replace(b'\0', b' ').decode(
                    'utf-8', 'replace').strip()
                return f', held by pid {entry.name} ({cmd[:160]})'
        except OSError:
            continue           # the process exited, or is not ours to read
    return ''


# ---- writing a verdict --------------------------------------------------------------------

def _print_rerun_verdict(flaky, real, crashed=()):
    """Say which failures the serial re-run cleared and which it reproduced, BY NODE. A node
    released because its WORKER died is labelled as that, never as a `load-flake`: the words
    would claim a serial re-run that never ran.
    """
    for node in flaky:
        label = 'worker-crash' if node in crashed else 'load-flake '
        print(f'{label} {node}', flush=True)
    for node in real:
        print(f'real        {node}', flush=True)


def _run_release(root, env, evidence, stamp, args):
    """The whole release gate, which ALWAYS ends by writing its result file and returns the
    verdict's exit code.

    A detached gate has no caller watching, so anything that escapes the stages is a `red`
    verdict naming itself rather than a `status` that answers `running` forever. The identity
    is the PRE-STAGE reading, so the verdict describes the bytes the stages saw, and a tree
    that moved while they ran is red.
    """
    identity = _identity(root)
    try:
        print(f'Verified source: {_verify_tree(root, env, args.python)} '
              f'(interpreter {args.python})', flush=True)
        verdict, stages, flaky, real = _release(root, env, evidence, stamp, args.first,
                                                args.budget, args.python, args.lock_wait)
    except Exception as exc:      # a dead gate must still leave a verdict
        verdict, flaky, real = 'red', [], []
        stages = [_entry('gate', 1, failed=[f'{type(exc).__name__}: {exc}'])]
    if moved := _identity_moved(identity, _identity(root)):
        verdict = 'red'
        stages = [*stages, _entry('gate', 1, failed=[moved])]
    crashed = [pair for stage in stages for pair in (stage.get('crashed') or [])]
    notes = [stage['crash_note'] for stage in stages if stage.get('crash_note')]
    # `mode`, `root` and `dirty` are what the restore rule keys on; `commit`, `dirty`,
    # `gate_script` and `stages_run` are what the merge keys on. `stages_run` is what RAN: a
    # gate resumed with `--from ui` is a release verdict over one stage.
    summary = dict(verdict=verdict, stages=stages, flaky=flaky, real_failures=real,
                   flake_ratio=(round(len(flaky) / (len(flaky) + len(real)), 2)
                                if flaky or real else None),
                   crashed=crashed, mode='release', root=str(root), **identity,
                   stages_run=sorted({str(s.get('stage')) for s in stages} & set(STAGES)))
    if notes:
        summary['crash_note'] = ' | '.join(notes)
    for stage in stages:
        if stage['exit_code'] and stage['log']:
            print(Path(stage['log']).read_text()[-16000:], flush=True)
    _print_rerun_verdict(flaky, real, {node for _worker, node in crashed})
    print(json.dumps(summary, indent=2), flush=True)
    _write_result(evidence, stamp, summary)
    return _EXIT.get(verdict, 2)


def _record_attached(evidence, stamp, root, stage, verdict=None, deliberate=False,
                     identity=None, moved=''):
    """Write a quality or tests verdict the way a release writes its own, and return it: with
    the `mode`, `root` and `dirty` the restore rule keys on, so a red here refuses the next
    arming until its restore is witnessed — unless it is a `deliberate` red-first proof.

    `identity` is the caller's PRE-STAGE reading of which bytes were judged; without one it is
    read here, which is right only for a caller that ran no stage. `moved` is what changed
    under the stage, which makes the verdict red whatever the stage said.
    """
    stages = [stage, _entry('gate', 1, failed=[moved])] if moved else [stage]
    verdict = 'red' if moved else verdict or ('red' if stage['exit_code'] else 'green')
    summary = dict(stage, verdict=verdict, stages=stages, mode=stage['stage'], root=str(root),
                   deliberate=deliberate, **(identity or _identity(root)),
                   stages_run=[stage['stage']] if stage['stage'] in STAGES else [])
    _write_result(evidence, stamp, summary)
    return summary


def _run_quality(root, env, evidence, stamp, args):
    """The quality mode: one stage, its verdict recorded, the stage's exit code returned."""
    identity = _identity(root)
    stage = _quality(root, env, args.python)
    summary = _record_attached(evidence, stamp, root, stage, identity=identity,
                               moved=_identity_moved(identity, _identity(root)))
    return stage['exit_code'] or _EXIT.get(summary['verdict'], 0)


def _run_tests(root, env, evidence, stamp, args):
    """The tests mode: one pytest selection, which ALWAYS ends by writing its result file — a
    detached run has no caller watching its exit code either.
    """
    identity = _identity(root)
    if _selects_browser(args.args):
        code, text = _sidecar_preflight(root, env, evidence, stamp, args.python)
        print(text, flush=True)
        if code:
            return code
    try:
        stage = _pytest(root, env, evidence, stamp, 'tests', args.deadline, args.args,
                        args.python, args.lock_wait, prelude=MEM_WAIT_CEILING_S)
    except Exception as exc:      # a dead gate must still leave a verdict
        stage = _entry('tests', 1, failed=[f'{type(exc).__name__}: {exc}'])
    summary = _record_attached(evidence, stamp, root, stage, verdict=_tests_verdict(stage),
                               deliberate=args.red_first, identity=identity,
                               moved=_identity_moved(identity, _identity(root)))
    if stage['log']:
        print(Path(stage['log']).read_text()[-16000:], flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return stage['exit_code'] or _EXIT.get(summary['verdict'], 0)


# ---- the command line ---------------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    """A bad CALL SHAPE exits 3, not argparse's default 2: `status` returns 2 for a gate still
    running, and a poll in progress must not read as a usage mistake.
    """

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write(f'{self.prog}: error: {message}\n')
        raise SystemExit(3)


def _parser():
    parser = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('root', type=Path)
    parser.add_argument('mode', choices=('release', 'quality', 'tests', 'status'))
    parser.add_argument('--from', dest='first', choices=STAGES, default='quality',
                        help='release: skip stages already green in this candidate')
    parser.add_argument('--detach', action='store_true',
                        help='release/tests: run beyond the action deadline; poll with '
                             '`status --stamp STAMP`')
    parser.add_argument('--stamp', default=None,
                        help='status: the stamp a --detach run printed')
    parser.add_argument('--wait', type=int, default=0, metavar='SECONDS',
                        help='status: block up to SECONDS for the verdict instead of '
                             'answering about this instant (0 = the immediate poll)')
    parser.add_argument('--python', default=PYTHON,
                        help='the interpreter (and, beside it, the ruff/mypy) every stage runs '
                             'under — point it at a worktree venv to gate an upgraded lock')
    parser.add_argument('--budget', type=int, default=RELEASE_DEADLINE,
                        help='release: the whole gate\'s wall clock (the detached child is '
                             'given DETACHED_DEADLINE, which no attached call may last)')
    parser.add_argument('--red-first', action='store_true',
                        help='tests: a deliberate red-first PROOF over the candidate — its red '
                             'is expected, recorded `deliberate`, and arms no restore')
    parser.add_argument('--deadline', type=int, default=1740,
                        help='tests: internal deadline in seconds for the one invocation')
    parser.add_argument('--lock-wait', type=int, default=_LOCK_WAIT_S, metavar='SECONDS',
                        help='release/tests: block up to SECONDS for the shared gate lock '
                             'before giving up (default %(default)s). Raise it with '
                             '`background: true` to pay ONE turn instead of one per ceiling '
                             'while another gate holds the lock')
    return parser


def _refuse_call_shape(parser, args):
    """Exit 3 on a flag its mode cannot honour: a flag accepted and ignored lets the caller
    plan around something that never happened.
    """
    if args.mode == 'status':
        if not args.stamp:
            parser.error('status needs --stamp <the stamp --detach printed>')
        if args.wait < 0:
            parser.error('--wait takes a non-negative number of seconds')
        return
    if args.wait:
        parser.error(f'--wait is a status-mode poll and does not apply to {args.mode} mode '
                     f'(it already runs to its verdict); poll a detached gate with '
                     f'`status --stamp STAMP --wait SECONDS`')
    if args.red_first and args.mode != 'tests':
        parser.error('--red-first marks a tests-mode proof; it does not apply to '
                     f'{args.mode} mode')
    if args.detach and args.mode not in DETACHABLE:
        parser.error(f'--detach is not available in {args.mode} mode '
                     f'(detachable: {", ".join(DETACHABLE)}); '
                     f'{args.mode} finishes inside one call')


def main():
    parser = _parser()
    # Everything argparse does not recognise is pytest's. A REMAINDER positional would start
    # at the first token after `mode` and swallow this script's own flags that follow it.
    args, pytest_args = parser.parse_known_args()
    args.args = pytest_args
    root = args.root.resolve(strict=True)
    if not (root / 'src/rsched').is_dir():
        parser.error('ROOT must contain src/rsched')
    evidence = _evidence_dir()
    stamp = args.stamp or f'{time.time_ns()}-{args.mode}'
    _refuse_call_shape(parser, args)
    if args.mode == 'status':
        return _status(evidence, args.stamp, wait=args.wait)

    # From here on this process can own pytest children, so a termination must reap them.
    # `status` spawns nothing and installs nothing.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _reap_live_groups)
    env = _env(root)
    # The restore rule, checked BEFORE a detached spawn so a refusal costs a second, not a
    # child. `quality` and `tests` are where a restore gets WITNESSED: they call it for its
    # marker and are never refused by it.
    refusal = _restore_gate(evidence, root)
    if refusal and args.mode == 'release':
        print(json.dumps(refusal, indent=2), flush=True)
        return 1
    if args.detach:
        started = _spawn_detached(root, evidence, stamp, args.first, args.python,
                                  mode=args.mode, args=args.args,
                                  lock_wait=args.lock_wait)
        print(json.dumps(dict(verdict='started', stamp=started, mode=args.mode,
                              poll=f'candidate_gate {root} status --stamp {started}'),
                         indent=2), flush=True)
        return 2
    if args.mode == 'release':
        return _run_release(root, env, evidence, stamp, args)
    print(f'Verified source: {_verify_tree(root, env, args.python)} '
          f'(interpreter {args.python})', flush=True)
    if args.mode == 'quality':
        return _run_quality(root, env, evidence, stamp, args)
    return _run_tests(root, env, evidence, stamp, args)


if __name__ == '__main__':
    sys.exit(main())
