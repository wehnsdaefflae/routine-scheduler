"""candidate_gate — run the release gate, or one of its parts, against an explicit tree.
usage: candidate_gate ROOT release [--from quality|fast|ui] [--detach] [--python BIN]
                                   [--lock-wait S]
       candidate_gate ROOT status --stamp STAMP [--wait SECONDS]
       candidate_gate ROOT quality
       candidate_gate ROOT tests [--detach] [--red-first] [--deadline S] [--lock-wait S]
                                 [PYTEST_ARGS ...]

--lock-wait is how long to BLOCK for the shared gate lock before giving up, in release and
       tests mode (default 30 — unchanged for every existing caller). Every gate on this box
       serializes on /tmp/rsched-gates.lock and a detached release gate holds it ~30 minutes,
       so a blocked caller used to get `invocation_error: the gate lock was still held` after
       30 s with pytest never run — no verdict at all, one turn burnt per 30 s. R2995
       (scheduler-builder, 2026-10-27) measured a child paying ~5 turns and ~4 minutes that
       way across six calls, and losing a planned red-first verification to it. Pass
       `--lock-wait 1500` with `background: true` and pay ONE turn for a verdict instead.
       It travels into a `--detach`ed child, which is the process that actually competes.

--detach works in release AND tests mode (the two that can outlast a `script` action); both
       print a STAMP at once and are polled with the SAME `status --stamp` call. It is
       REFUSED in quality and status mode rather than silently ignored (F651).
--wait   is status mode's BLOCKING poll: sleep until the verdict file appears, up to SECONDS,
       then print and exit exactly as a bare poll would. Without it `status` returns at once,
       byte for byte as before. A release gate takes ~30 min of wall clock, which cost its
       callers ~25 one-turn polls per run (R2663, measured over 5 scheduler-builder runs);
       `--wait 1500` plus one re-poll covers that in two calls. A wait that ELAPSES without a
       verdict still prints `running` and exits 2 — waiting is not knowing.

verdicts: green (release) · flaky (releasable: a fast- or browser-stage failure that passed the
          gate's own serial re-run, OR a crashed xdist worker whose node another worker ran to a
          PASS in the same session — `crashed` and `crash_note` name the dead worker and the
          node) · red (a real failure — restore) · timeout (a stage ran out of clock, or its
          nodes reached no verdict anywhere, or pytest NEVER RAN — nothing known about it, so
          re-run with `--from`. "Never ran" is the `invocation_error` case: a bad path or flag
          (pytest exit 4/5), or the shared gate lock still held at the ceiling (flock exit 1
          with a zero-byte log at exactly the wait). Until 2026-11-10 those came back as `red`
          even though the payload said they were not one, and the re-arm guard then demanded
          the restore of a candidate no check had examined; a caller keying on exit 1 now sees
          exit 2 for them, and `--lock-wait S` is the way to block for a busy box instead)
          GREEN AND FLAKY BOTH MEAN EVERY STAGE RAN, browser suite included (R2895): a cleared
          flake continues the stage loop, so `stages` carries one entry per stage either way
          and `flaky` accumulates across them. Only red, timeout and unavailable leave early,
          and each names the stage it stopped at.
          · unavailable (a stage could not run at all for want of a credential — also nothing
          known; never confused with red).
          · refused (release mode only, exit 1): the LAST release verdict over THIS tree was
          red and the paths it was given are still dirty. A red authorizes only the restore
          (operator, 2026-10-25: *"Keep the rule AND make it enforceable — the gate should
          refuse to re-arm over a tree whose previous verdict was red unless a restore
          happened"*). The payload names `red_stamp` and `still_dirty`. The way through, and
          it is cheap: restore those paths, run `candidate_gate ROOT quality` (seconds — it
          witnesses the restore and writes the marker), then re-apply and arm again. Nothing
          to restore, an older red that recorded no diff, or a tree git cannot read all fall
          OPEN — the check never refuses on inference. A red over ANOTHER tree (a worktree)
          never refuses this one.
exit:     0 release · 1 restore (red, or refused for an unrestored red) · 2 unfinished
          (timeout, unavailable, or a `status` poll that found the gate still running) ·
          3 bad call shape. 2 is never an invocation error: a poll in progress is not a usage
          mistake (F648).
child-safe: a CHILD run holds no `shell` action, so it drives this script through the
          `pytest-run` util: `gu pytest-run --json --cmd "python3
          <checkout>/deploy/gate/candidate_gate.py <tree> tests -q -n 0 <paths>
          -p no:rerunfailures -W ignore::pytest.PytestConfigWarning"`. `--json` is required
          there or the output clips to a bare verdict. The two pytest flags are not optional
          in a child: its sandbox denies the rerun plugin's status-socket bind, so pytest exits
          3 before collection (R3872). The flags cost the rerun shield, so a real flake reads
          as a failure there and wants one serial re-run.
"""
import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

#: The interpreter every stage runs under. It is the image's baked venv by default, which is
#: built from the committed lock — so a candidate that CHANGES the lock has to point `--python`
#: at the venv it synced, or the gate tests the packages that were not upgraded.
PYTHON = '/opt/rsched-venv/bin/python'
#: The `script` action caps timeout_s at 1800s, so an ATTACHED gate must fit inside one call
#: with room to write its verdict. Everything past this is reported as `timeout`, never as red:
#: an unfinished suite is not a failing one.
RELEASE_DEADLINE = 1680
#: A DETACHED gate outlives the call that started it, so it is bounded by the work instead of
#: by the action: the browser suite runs on one worker (tests/conftest.py puts the whole
#: directory in one xdist_group) at a measured 6–7.6 s per item, which is ~30 min for 276 of
#: them — more than a whole attached gate is allowed to last. This is what makes a release
#: gateable at all; it is not a licence to let one run forever.
DETACHED_DEADLINE = 5400
#: The floor a browser stage needs to have any chance of finishing. Starting it with less than
#: this buys 20 minutes of work and a `timeout` verdict that says nothing about the candidate,
#: so the gate refuses up front and names the way to run it instead.
UI_SERIAL_FLOOR_S = 2100
#: The ceiling ONE stage may last, whatever budget is left (R3428 from `scheduler-builder`).
#: A detached gate is bounded by DETACHED_DEADLINE, and the stage loop handed `ui` whatever
#: remained of it — so a stage WEDGED on a single node (pytest's own 300 s timeout does not
#: fire inside a Playwright wait) ran for 80 minutes holding /tmp/rsched-gates.lock, and a
#: human killed it before the deadline that would have written its result. Twice on
#: 2026-11-14, each time discarding a stage that was 99% green: 2,403 passed, zero failures.
#: MEASURED from this box's own 92 recorded `ui` stages (`.gate-evidence/memory-peaks.jsonl`,
#: 2026-11-15): 89 ran in 30-1,283 s and the only others were the three wedges, at 5,219 /
#: 5,723 / 6,779 s. 1,800 s is 40% clear of the slowest healthy stage and ends every wedge,
#: and the kill path already folds the progress ledger into the verdict — so the stage reports
#: what it HAS (its passes, its failures, the nodes left unresolved by name) instead of
#: nothing at all.
STAGE_CEILING_S = 1800
#: The longest prelude a stage may be granted. `tests/memgate.py` waits up to
#: `RSCHED_TEST_MEM_WAIT_S` (1200 s by default) for memory before admitting a session, and that
#: wait is the prelude's largest term; a session still not testing after it is waiting on
#: something this gate should report rather than fund.
MEM_WAIT_CEILING_S = 1200
#: How often the stage watcher looks for the first test `start` row while a session is still in
#: its prelude (the flock wait, collection, `tests/memgate.py`'s memory wait). Short enough that
#: the testing clock starts within a few seconds of the first test, long enough to cost nothing:
#: one small file read per interval, and the wait itself is a `process.wait` timeout.
_TEST_START_POLL_S = 5
#: A serial re-run exists to tell a load flake from a real failure (F523). More than this many
#: distinct failures is not a flake pattern — it is a broken candidate, and re-running it twice
#: only spends the deadline.
MAX_RERUN = 25
#: Which pytest selection each stage's serial re-run uses (D173, operator 2026-10-09 option c).
#: `fast` is the default selection (no marker) and `ui` is the browser marker, so each stage
#: re-runs ITS OWN failures and cannot borrow the other's. `quality` is deliberately absent: a
#: ruff/mypy failure is deterministic, so re-running it could only ever launder a real red.
RERUN_MARKER = {'fast': (), 'ui': ('-m', 'ui')}
#: The preflight's exit code for "this gate does not hold the browser credential". Distinct from
#: every real failure code because it produces the `unavailable` verdict rather than `red`
#: (D148-B): a stage that never ran has told you nothing about the candidate, and reporting that
#: as red is what trains a reader to disbelieve a genuine one.
MISSING_CREDENTIAL = 77
STAGES = ('quality', 'fast', 'ui')
#: The one lock every gate and every ad-hoc test run on this box serializes on.
GATE_LOCK = '/tmp/rsched-gates.lock'  # noqa: S108 — a box-wide lock, not temp-file handling


def _main_checkout():
    """The repository's MAIN checkout, whichever copy of this script is running.

    A candidate's worktree holds its own copy of `deploy/gate/`, and two things must be the
    same ones whichever copy is called: the evidence dir, which `deploy/merge-to-main.py` reads
    under the main checkout, and the browser-stage client, whose runner is the main checkout's.
    `--git-common-dir` is the one directory every worktree of a repository shares, so its parent
    is the main checkout by construction; where git cannot say, the checkout this file sits in
    stands in.
    """
    here = Path(__file__).resolve()
    try:
        common = subprocess.run(
            ['git', '-C', str(here.parent), 'rev-parse', '--path-format=absolute',
             '--git-common-dir'],
            capture_output=True, text=True, check=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        common = ''
    return Path(common).parent if common else here.parents[2]


CHECKOUT = _main_checkout()
#: THE BROWSER STAGE RUNS IN ITS OWN CONTAINER (compose service `uitest`, deploy/uitest/ in the
#: checkout). Run here it shared the engine container's 5 GiB memory cgroup with the daemon —
#: four xdist workers, four Playwright drivers and ~25 Chromium processes — and the kernel's OOM
#: killer took the DAEMON eight times between 2026-10-22 and 2026-10-30, ending the container
#: and orphaning every live run (`journalctl -k` on the host; each kill sits one to two minutes
#: before a burst of `orphaned_run` rows). This client hands the command to that container and
#: streams it back, so the gate lock, the log, the exit code and a SIGTERM all behave as if the
#: suite ran here. It is the MAIN checkout's copy whatever tree is under test: the client and the
#: runner are one protocol, and the runner is the main checkout's.
UITEST_SUBMIT = str(CHECKOUT / 'deploy' / 'uitest' / 'submit.py')
#: The pytest plugin every gated invocation loads (`-p gate_progress`). It lives beside this
#: script and a browser job carries it along, so the container loads the copy this gate does
#: whichever checkout it was called from.
GATE_PROGRESS = Path(__file__).resolve().parent / 'gate_progress.py'
#: Named in every browser-stage refusal: the suite attaches over CDP to the compose `chrome`
#: sidecar and serves its fixture console back at the engine's own address on that network, so
#: a wedged sidecar is a sidecar problem and never a candidate problem.
SIDECAR_WEDGED = ('browser sidecar {endpoint} is wedged — it accepts TCP but never attaches '
                  'over CDP. Restart the compose `chrome` service '
                  '(docker compose restart chrome).')


#: How many gate STAMPS keep their evidence. Older stamps are pruned whole, so a kept stamp
#: always has its full set (log + progress + result) rather than a half-readable remnant.
#: 40 covers several runs' worth of gates, which is what `gate_evidence_fold` reads back.
EVIDENCE_KEEP_STAMPS = int(os.environ.get('AUDIT_GATE_EVIDENCE_KEEP', '40'))
#: Where evidence lands unless `AUDIT_GATE_EVIDENCE` names another dir: ONE directory for every
#: tree on the box, under the main checkout, which is where `deploy/merge-to-main.py` reads a
#: stamp's result back.
DEFAULT_EVIDENCE = CHECKOUT / '.audit-wt' / '.gate-evidence'


def _stamp_of(name):
    """The stamp prefix of an evidence filename, or '' when it does not carry one.

    Every evidence file is written as `<stamp>[-<label>].<kind>`, where the stamp is the
    monotonic integer in `_stamp()`. Grouping by it is what lets retention drop a gate's whole
    evidence set at once.
    """
    head = name.split('-', 1)[0].split('.', 1)[0]
    return head if head.isdigit() else ''


def _prune_evidence(evidence, keep=None):
    """Keep the newest `keep` stamps' evidence; delete older stamps whole. Returns stamps removed.

    WHY (F551): nothing ever deleted gate evidence. Measured 2026-10-03 the directory held
    351 MB across 1297 files in 294 stamps — up from 251 MB / 828 files three weeks earlier —
    and it is inside the repo tree, so every repo-wide text search had to exclude it or drown in
    gate logs. Retention follows the `.util_outputs/` pattern the rest of this system uses: a
    bounded window, pruned at WRITE time, so no separate sweep has to remember.

    Never raises into a gate: losing old logs must not fail the run that is producing new ones.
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
    # The stamp is monotonic, so lexicographic order on equal-length digits is chronological;
    # sort numerically so a shorter/longer stamp cannot jump the queue.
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
    # Evidence must never land inside the tree under test (it would dirty the candidate) and
    # never outside a writable root: root.parent is unwritable for the live checkout itself.
    evidence = Path(os.environ.get('AUDIT_GATE_EVIDENCE', DEFAULT_EVIDENCE))
    try:
        evidence.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SystemExit(f'gate evidence dir {evidence} is not writable: {exc}') from exc
    _prune_evidence(evidence)
    return evidence


def _tree_dirty(root):
    """Every path git reports modified/untracked in `root`, sorted — or None if git cannot say.

    The None is the whole point of the signature. This feeds a REFUSAL, and the difference
    between "the tree is clean" and "I could not read the tree" is the difference between
    clearing a red and fabricating a clearance. A check that repairs its own evidence passes
    with its fix removed (.memory/self-repairing-checks-stay-green), so an unreadable tree
    falls open and says so instead of answering `()`.
    """
    try:
        done = subprocess.run(['git', '-C', str(root), 'status', '--porcelain=v1'],
                              capture_output=True, text=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return tuple(sorted(ln[3:].strip() for ln in done.stdout.splitlines() if ln[3:].strip()))


def _tree_commit(root):
    """The HEAD commit of `root`, or None if git cannot say.

    Recorded into every verdict so a merge can check that a stamp covers the BYTES it is
    about to land: a verdict that names no commit identifies a tree only by path, and a
    path's content moves. None (never a guess) when unreadable, for `_tree_dirty`'s reason.
    """
    try:
        done = subprocess.run(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                              capture_output=True, text=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


def _script_identity():
    """This gate script's own path and content hash, recorded into every verdict.

    Candidate worktrees each hold a copy of this file, so WHICH copy produced a verdict is
    otherwise unknowable afterwards; the hash also tells a doctored or stale copy apart from
    the one the repo ships.
    """
    me = Path(__file__).resolve()
    try:
        digest = hashlib.sha256(me.read_bytes()).hexdigest()
    except OSError:
        digest = None
    return {'path': str(me), 'sha256': digest}


def _identity(root):
    """WHICH BYTES a verdict is about: the gated head, the tree's cleanliness and this script.

    Read once BEFORE the stages and recorded as read. `dirty` is None — not `()` — when git
    cannot say, because a merge that treats UNKNOWN as clean clears a candidate on the one
    reading that proves nothing; the merge refuses an unrecorded dirty list for that reason.
    """
    return {'commit': _tree_commit(root), 'dirty': _tree_dirty(root),
            'gate_script': _script_identity()}


def _identity_moved(before, after):
    """What changed under the gate while it ran, as one sentence, or '' if nothing did.

    A commit made mid-gate, or a dirty start committed meanwhile, would otherwise be recorded
    as "this clean head was gated" by a reading taken at the end — and the merge would land
    bytes no stage ever saw.
    """
    if before['commit'] != after['commit']:
        return (f'the tree moved under the gate: {before["commit"]} when it started, '
                f'{after["commit"]} when it ended — nothing was gated whole')
    if list(before['dirty'] or ()) != list(after['dirty'] or ()):
        return ('the working tree changed under the gate: '
                f'{list(before["dirty"] or ())} when it started, '
                f'{list(after["dirty"] or ())} when it ended — nothing was gated whole')
    return ''


def _open_reds(evidence, root):
    """Every RED verdict over THIS tree since its newest green release, newest first, as
    (stamp, summary) pairs — release, tests and quality alike.

    Keyed on `root` because one evidence dir serves every tree on the box: scheduler-builder
    gates its own `.audit-wt/<item>` worktrees through this same directory, and a red over one
    tree may never refuse a gate over another — which is also what keeps a red-first PROBE
    apart from a red on the candidate, since a red-first probe runs in a throwaway worktree;
    a proof that must run IN the candidate says so with `tests --red-first`, and its red is
    recorded `deliberate` and arms nothing.
    Every mode counts (F1003): an attached `tests` or `quality` red is as much a verdict on the
    candidate as a release red, and reading release reds alone left the author as the only
    check on the reds that matter most — the ones fixed forward inside a candidate. A green
    release ends the window: what it judged, it judged whole.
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
    """Refuse a release arming over a tree whose last red diff is STILL THERE. None = allowed.

    self-audit's `stages/act-apply-fixes.md` says a `red` verdict authorizes only the restore.
    On 2026-10-24 self-audit fixed forward over a red quality stage instead, recorded it as a
    shortfall, and asked rather than edit the rule while it was inconvenient. The operator's
    answer, verbatim: *"Keep the rule AND make it enforceable — the gate should refuse to
    re-arm over a tree whose previous verdict was red unless a restore happened."* This is that
    enforcement, and it lives here because the gate is the only thing that sees every arming.

    WHAT IT CAN AND CANNOT KNOW, stated rather than implied. No inspection of a final tree can
    tell "restored, then re-applied" from "fixed forward in place": `git restore` leaves no
    trace and both end at a different tree. So the evidence is this gate's OWN observation —
    a red records the paths it was given, and the marker is written the first time any later
    call sees those paths clean. That makes the way through a restore the gate actually
    witnessed, at the cost of one cheap `quality` call (seconds) in the loop:
        red → `git restore`/stash the paths → `candidate_gate ROOT quality` → re-apply → arm.
    A caller who never restores never gets the marker, which is the point.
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
        # A red recorded by a gate whose pytest never RAN (a bad path, a selection matching
        # nothing, or the shared lock still held at the ceiling) has looked at no tree, so it
        # authorizes no restore. Older results on disk can still carry that shape even now the
        # verdict is composed as `timeout`, and this guard reads the newest result FILE — so
        # the check belongs on both sides. Measured 2026-11-10: a 30 s lock wait expired while
        # another gate hung, and this guard then demanded the restore of three fixes that were
        # green on their own suites and had never been examined by the gate it cited.
        print(f'NOTE: gate {stamp} recorded `red` but its own result says pytest never ran '
              f'(invocation_error) — nothing was examined, so no restore is owed', file=sys.stderr)
        return None
    if (evidence / f'{stamp}.restored.json').exists():
        return None
    red_dirty = set(summary.get('dirty') or ())
    if not red_dirty:
        # The red recorded no diff (an older gate, or git was unreadable then): nothing to
        # compare, so nothing to refuse. Falling open on absent evidence, never on inference.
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


def _env(root):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(root / 'src'),
               str(Path(__file__).resolve().parent))), RSCHED_SKIP_DOCS_BUILD='1',
               PYTHONUNBUFFERED='1')
    # THE BROWSER SUITE LAUNCHES ITS OWN BROWSER (operator, 2026-10-22: "Maybe we shouldn't use
    # the sidecar for browser tests at all anymore"). Measured 2026-10-21: the per-test cost is
    # the same either way (28.3 s local vs 29.8 s attached over the same 22 items) but sharing
    # ONE browser pinned all 599 items to a single xdist worker — 913 s of work run serially.
    # A browser per worker lets the directory spread, so the stage is bounded by cores.
    #
    # The sidecar remains ONE VARIABLE away for watching tests run: export RSCHED_TEST_CDP
    # (and BROWSER_CDP_TOKEN) before calling this gate and the harness attaches instead,
    # re-pinning the group as before. We no longer SET it here, so an unset environment means
    # the fast default rather than an unreachable sidecar.
    if env.get('RSCHED_TEST_CDP'):
        env.setdefault('RSCHED_TEST_BIND', '172.30.7.2')
    else:
        env.setdefault('RSCHED_TEST_BIND', '127.0.0.1')
    # The sidecar's CDP port sits behind a bearer proxy (deploy/browser-auth-proxy.py): CDP
    # authenticates nothing of its own and the engine container is one network away. Without
    # the token every browser test fails at its session fixture, which reads as a wedged
    # sidecar rather than as a missing credential.
    #
    # The token arrives ENV-FIRST, because a routine script running this gate DECLARES it
    # (`secrets:` in its header) and the engine injects declared secrets into its environment —
    # the operator's answer to D148, 2026-09-25. Until that declaration existed, every gate a
    # SCHEDULED run executed was structurally quality+fast only: the var was absent from the
    # script sandbox, and the direct read of ~/.config/routine-scheduler/secrets.env that stood
    # here instead raised PermissionError under Landlock regardless of the file's POSIX mode
    # (F550). It last passed on 2026-09-22, from an operator session with the var already set.
    #
    # There is deliberately no file fallback now. A missing credential must present as a
    # missing credential — `_sidecar_preflight` names it — and not as a red verdict wearing the
    # same word a real regression gets.
    return env


def _selects_browser(extra):
    """Does this pytest selection include the browser suite? `-m ui` and `-m ""` (everything)
    do; the default selection (`-m "not ui"` in addopts) does not.
    """
    return '-m' in extra and extra[extra.index('-m') + 1] in ('', 'ui')


def _uitest(env, extra):
    """The prefix that runs a browser selection in the `uitest` container, or [] to run here.

    ATTACHED mode (`RSCHED_TEST_CDP`, to watch the tests in the sidecar) stays here: it pins the
    suite to one worker and the browser lives in the sidecar's own cgroup, so it never loaded
    this one — and the `uitest` container is not on the sidecar's network.
    """
    if env.get('RSCHED_TEST_CDP') or not _selects_browser(extra):
        return []
    return [sys.executable, UITEST_SUBMIT, '--carry', str(GATE_PROGRESS), '--']


def _verify_tree(root, env, python):
    """Prove which src/ the interpreter loads. A gate whose tree you did not check is not
    evidence (F495): without PYTHONPATH, `import rsched` resolves to the venv's editable
    install of the LIVE tree and the run greenly tests main.
    """
    probe = subprocess.run([python, '-c', 'import rsched; print(rsched.__file__)'],
                           cwd=root, env=env, capture_output=True, text=True, check=True)
    loaded = Path(probe.stdout.strip()).resolve()
    if not loaded.is_relative_to(root / 'src'):
        raise RuntimeError(f'wrong source loaded: {loaded}')
    return loaded


def _sidecar_preflight(root, env, evidence, stamp, python):
    """Prove ONE isolated browser context works before spending a half-hour suite on a browser
    that cannot serve it — whichever browser this stage will use.

    DEFAULT (no `RSCHED_TEST_CDP`): the suite launches its own browser per worker, so the
    preflight LAUNCHES one. What it is proving changed with the operator's 2026-10-22 decision
    to stop using the sidecar for tests; what it is for did not — a browser stage that cannot
    open a page must say so in one line instead of as 599 Playwright tracebacks.

    ATTACHED (`RSCHED_TEST_CDP` set, to watch the tests run): the sidecar, as before. A wedge
    answers /json/version normally while `connect_over_cdp` never returns, so the failure has to
    be NAMED: Playwright's traceback describes a timeout and reads like a candidate failure, and
    the one line that tells a reader what to do is the suite's own wording. Print that, keep the
    traceback in the evidence file for whoever wants it.
    """
    if not env.get('RSCHED_TEST_CDP'):
        # Acquire the browser THE SUITE'S OWN WAY (tests/browsersource.acquire) rather than with
        # a bare launch(): Playwright pins a bundled revision that an image may not carry
        # (`chromium_headless_shell-1248` absent while 1243 is installed — this gate's own
        # preflight red, 2026-10-22), and the fallback to the newest installed build lives in
        # that module. A preflight that cannot start the browser the stage then starts fine is
        # a false red, which is the one thing a preflight must never produce.
        launch = ('import sys; sys.path.insert(0, "tests"); '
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
            # The client's "no runner answered" shares this code ON PURPOSE: a browser stage
            # with no container to run in has told us nothing about the candidate either.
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
    code = ('import os; from playwright.sync_api import sync_playwright; '
            'p=sync_playwright().start(); '
            'b=p.chromium.connect_over_cdp(os.environ["RSCHED_TEST_CDP"], timeout=15000, '
            'headers={"Authorization": "Bearer " + os.environ.get("BROWSER_CDP_TOKEN", "")}); '
            'c=b.new_context(); page=c.new_page(); '
            'page.set_content("<title>Gate preflight</title>"); '
            'assert page.title()=="Gate preflight"; '
            'c.close(); p.stop(); print("Sidecar isolated-context preflight passed")')
    # A credential this gate does not HAVE is not a verdict about the candidate (D148-B, and
    # F550's actual cost). Checked before the probe runs, because an unauthenticated CDP
    # connect answers HTTP 401 and Playwright reports that as a connect failure — which the
    # caller would otherwise read with the same word a real regression gets. Only reachable on
    # the ATTACHED path now: the default launches and needs no bearer.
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


def _progress(path):
    """Fold one stage's progress ledger into what the verdict is allowed to say about it.

    Returns `failed` (nodes a worker reported failing), `unfinished` (nodes started and never
    resolved ANYWHERE — nothing is known about them) and `crashed` (nodes whose worker died
    mid-test and which another worker then ran to a PASS in the same session), plus a `note`
    naming the dead worker in words.

    Why `crashed` is its own category (F693, and R2574 from scheduler-builder, which cost it
    three release gates and two restores of a sound candidate in one morning): when an xdist
    worker dies, its `start` row never gets its `finish`, the report row it was about to write
    is lost, and xdist hands the node to another worker. pytest's summary counts the dead
    worker as `1 failed` and exits 1 — while the gate's own failure list is EMPTY, because no
    worker ever reported a failure. That produced `verdict: red` with `failed: []`,
    `flaky: []`, `real_failures: []` three times on 2026-10-15 (stamps 1792037914828982094,
    1792039171068015983, 1792040549932127948), each time over a node that PASSED on `gw11`
    five log lines later, and each red named nothing a builder could act on.
    A pass recorded by a DIFFERENT worker is the whole evidence: it is this gate's own ledger,
    written by the process that ran the test, not a re-reading of a log.
    """
    active, failures, passed = set(), [], {}
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:      # a row cut off mid-write is absent evidence, never a crash
            continue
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
    folded = dict(failed=sorted({str(f.get('nodeid')) for f in failures if f.get('nodeid')}),
                  # Both pair lists carry the SAME shape — a `[worker, node]` list, which is
                  # also what they serialise to. `unfinished` used to be a tuple in-process and
                  # an array on disk, so a caller comparing the two halves of one payload got
                  # different answers depending on whether it had been through JSON.
                  unfinished=sorted([worker, node] for worker, node in active - resolved),
                  crashed=sorted([worker, node] for worker, node in resolved))
    if resolved:
        folded['note'] = 'worker crashed: ' + '; '.join(
            f'{worker} died running {node}, which PASSED on '
            f'{"/".join(sorted(passed[str(node)] - {worker}))}'
            for worker, node in sorted(resolved))
    return folded


#: PGIDs of the pytest children running right now, so a gate that is TERMINATED can take its
#: own children with it (F652). `start_new_session=True` below is what makes the deadline kill
#: work — it gives the child its own process group, so one `killpg` reaps flock, pytest and
#: every xdist worker — but that same new group is why the engine terminating THIS process
#: leaves them alive: they are no longer in the group it signals. Measured 2026-10-10: PIDs
#: 41333/41334 (flock + pytest) survived the engine's "process group terminated" and kept
#: /tmp/rsched-gates.lock, so the next gate came back `exit 1, failed [], empty log` after the
#: 30 s flock ceiling — a verdict that reads exactly like a red whose output vanished, and
#: which can block the builder's release for a whole browser stage.
_LIVE_GROUPS: set[int] = set()


def _reap_live_groups(signum, _frame):
    """Kill the pytest children this gate started, then die of the same signal.

    Installed in `main()` only, never at import: this module is imported by its own offline
    checks, and a handler installed there would change THEIR signal behaviour. The re-raise
    keeps the exit status honest — a terminated gate must not report itself as a clean exit,
    and `status` must not find a verdict file it never wrote. That re-raise is also why the
    checks drive this through a REAL subprocess: anything calling this function in-process
    dies with it, which is the behaviour and not a flaw in it.
    """
    _kill_live_groups()
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def _kill_live_groups():
    """SIGTERM every tracked child group and forget it. Split out of the handler so it can be
    checked in-process: the handler's re-raise kills its own caller, which makes the handler
    itself untestable except through a real subprocess. A pid that is already gone is not an
    error — a stage that finished and discarded its pid races a signal arriving right after.
    """
    for pgid in list(_LIVE_GROUPS):
        try:
            os.killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    _LIVE_GROUPS.clear()


#: Where a per-stage memory sample is read from, and the durable record it accumulates into.
#: D226 (operator, 2026-10-31, option c): *"have the gate sample memory.current / memory.events
#: per stage into its evidence directory … then set the caps from one week of real peaks"* — so
#: the file is NOT stamp-prefixed and `_prune_evidence` (which only groups digit-stamped names)
#: leaves it alone across the ~40-stamp window.
CGROUP = Path('/sys/fs/cgroup')
MEMORY_PEAKS = 'memory-peaks.jsonl'
#: Sampling interval. A stage runs 30 s to ~6 min, so 2 s gives tens to hundreds of samples —
#: enough for a peak, cheap enough that the thread never competes with the suite.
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
    """What this cgroup HOLDS that dropping cache cannot free: `anon` plus swapped-out pages.

    `memory.current` — what the sampler reads for `peak_bytes` — counts the PAGE CACHE too, and
    the kernel fills a cgroup with cache up to its limit and then reclaims it. So a stage reading
    96-100% of `memory.max` is the ordinary shape of a busy cgroup, not one about to be killed:
    51 covering fast stages from 2026-11-01 read median 96.6% (14 at 100.0%) and the cgroup's
    `oom_kill` stayed 0 throughout (operator's memory check, 2026-11-09). An OOM is decided by
    what cannot be reclaimed, so that is the figure a ceiling is set from. None when unreadable.

    THAT RUN OF ZEROES ENDED. A fast stage took 13 `oom_kill`s on 2026-12-24 — and this figure
    did not see it coming either: the killed stage HELD 43.3% of the limit while the three
    gates before it held 56.7/56.9/56.8 and were never touched. The host's swap was exhausted
    (1,180 kB free of 4.19 GB), so reclaim failed at a share that is normally comfortable.
    Neither percentage is a predictor; `_cgroup_events`'s `oom_kill` is the only counter that
    states what happened, which is why the stage verdict now carries it.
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

    READ THE SCOPE LIMIT BEFORE DRAWING A CONCLUSION FROM THIS (R3099, settled 2026-10-31): a
    container restart starts a FRESH memory cgroup, so counters read after one cover only the
    time since it, and a kill that ended the previous container is recorded in the cgroup that
    died. Sampled DURING a stage these numbers are live and meaningful — `high`/`max` rising
    means the ceiling is being hit right now. They can never establish that no OOM happened;
    only the HOST's `journalctl -k` can, which no routine can reach.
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

    WHAT IT CAN AND CANNOT SEE, stated here because the next reader will otherwise believe the
    wrong thing (scheduler-builder, R3117): `quality` and `fast` run in THIS container, so these
    numbers are the ones that matter for them — the daemon shares this cgroup, which is what the
    whole question is about. The `ui` stage does NOT: the operator's 0.478.0 moved it into the
    `uitest` compose service with a 4 GiB cgroup of its own, and a process in this container
    cannot read a sibling container's cgroup. So a `ui` row here describes what the gate's own
    client and the daemon were doing while the browsers ran ELSEWHERE — near-idle, and reassuring
    about nothing. `covers_stage_work` carries that distinction into the record rather than
    leaving it to be inferred from a number that looks fine.

    It NEVER raises into a gate. `gate_progress.py` could kill any pytest session it
    observed (F815, found by scheduler-builder's R3093: three gates died in one hour, one over
    an untouched tree) because it did real work inside the harness with no guard. A sampler is
    the same class of thing — instrumentation beside a test run — so every read is guarded and
    the thread is a daemon: the worst a broken sampler may cost is the sample.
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
        # `memory.peak` is the kernel's own high-water mark for the whole cgroup lifetime, so it
        # is reported ALONGSIDE the sampled peak rather than instead of it: the sampled number is
        # this stage's, the kernel's is since the container started.
        if not self.samples:
            return {}
        end_events = _cgroup_events()
        row = {'stage': self.label, 'scope': 'engine-container',
               'covers_stage_work': self.label != 'ui',
               'peak_bytes': self.peak, 'samples': self.samples,
               'seconds': seconds, 'cgroup_peak_bytes': _cgroup_int('memory.peak'),
               'limit_bytes': self.limit}
        if self.limit:
            row['peak_pct_of_limit'] = round(100.0 * self.peak / self.limit, 1)
        # `peak_bytes` includes reclaimable page cache (`_held_bytes`); this is the share that
        # decides an OOM. Absent when `memory.stat` could not be read — never a zero.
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
    """What RAN, as one short key: the paths, the marker expression and the worker count.

    R3599 (scheduler-builder) measured why the rows could not price anything: all 1,004 of them
    carry `stage` and nothing else, so the `tests` label pools a two-file `-n 0` call with a
    whole-suite run — 754 rows spanning 500-4,393 MB. Pooled, they have no mode; keyed, each
    selection has its own distribution. Those three terms are what change the hold (the same
    paths at 4 xdist workers hold ~2.4 GB more than at none), and a digest keeps a whole-suite
    call's paths from becoming a 4,000-character field.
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


def _prelude(left, ceiling):
    """How long a stage may spend BEFORE its first test, out of the gate's own spare budget.

    A stage's testing deadline is `min(left, ceiling)`, so `left - ceiling` is time the gate
    holds that this stage's tests cannot use. That — and only that — is what pays for the
    prelude: a gate with no spare grants none and behaves exactly as it did before this change,
    which is what keeps an ATTACHED release gate inside the `script` action's 1800 s cap.
    Capped at MEM_WAIT_CEILING_S because the prelude's largest term is the memory wait, and a
    gate that waits longer than that wait can last is waiting on something else.
    """
    return max(0, min(int(left) - int(ceiling), MEM_WAIT_CEILING_S))


def _first_test_at(progress):
    """When this stage's FIRST test began, from the progress ledger, or None if none has.

    The ledger is `gate_progress.py`'s own append-only file, written by the process that runs
    the tests — and for a browser stage `deploy/uitest/submit.py --carry` writes it to this
    HOST path from inside the uitest container, so the same read works for every stage. A
    `start` row is the only thing that means "the suite is running": a session may sit before
    it in the flock wait, in collection, or in `tests/memgate.py`'s memory wait.
    """
    try:
        with Path(progress).open(encoding='utf-8') as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:          # a half-written row, by construction possible
                    continue
                if row.get('event') == 'start' and row.get('time'):
                    return float(row['time'])
    except OSError:
        return None
    return None


def _await_tests(process, progress, deadline, grace):
    """Wait for the stage, giving it `deadline` seconds OF TESTING plus `grace` before them.

    The operator's answer of 2026-11-19, verbatim: *"Start the stage deadline when its tests
    begin, not when the process starts"*. R3606 (scheduler-builder) measured what the other
    reading costs: D253's gate spent its ui stage's first 20 minutes in `tests/memgate.py`'s
    memory wait, was then admitted under a bound by 0.556.0's new behaviour, and ran into
    STAGE_CEILING_S with ~10 minutes left for a stage that needs 1,121-1,289 s. Exit 124,
    `failed: []`, two nodes unresolved — a verdict that is neither pass nor failure, bought
    with 30 minutes of browser gate.

    Before 0.556.0 this could not happen: the memory wait ended in `pytest.exit(3)`, so a stage
    that waited never reached its deadline. Now waiting can be followed by running, and the two
    clocks competed for one budget. The deadline exists to end a WEDGED suite (R3428: three
    stages held the lock for 80+ minutes), and time spent waiting for memory is not that.

    `grace` bounds the pre-test phase — the flock wait plus whatever the session spends before
    its first test — and is spent only if nothing has started yet. It comes out of the gate's
    own spare budget, so a stage can never be granted a prelude the gate does not have, and an
    attached gate with no spare behaves exactly as it did before.
    """
    hard = time.monotonic() + max(1, deadline) + max(0, grace)
    began = None
    while True:
        if began is None:
            began = _first_test_at(progress)
            if began is not None:
                # From here the clock is the one the operator asked for: `deadline` seconds of
                # TESTING, however long the prelude took.
                hard = time.monotonic() + max(1, deadline)
        left = hard - time.monotonic()
        if left <= 0:
            break
        try:
            code = process.wait(timeout=min(left, _TEST_START_POLL_S))
        except subprocess.TimeoutExpired:
            continue
        # One last read, because a stage can finish INSIDE a poll interval and never be looked
        # at while it ran — measured on a 1.2 s `tests` call, which reported `began=None` with
        # six tests passed. `None` has to mean "no test ever started", so it is only ever the
        # answer once the ledger has been read after the session ended.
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

    The lock serializes browser gates against any other scheduler test invocation on this box:
    several xdist workers plus a second concurrent gate is the OOM this host has already hit.

    `deadline` is seconds OF TESTING: `_await_tests` starts counting it at the first test the
    progress ledger records, and `prelude` bounds everything before that — the flock wait,
    collection, and `tests/memgate.py`'s memory wait (operator, 2026-11-19: *"Start the stage
    deadline when its tests begin, not when the process starts"*; R3606 for what the other
    reading cost). The stage's `seconds` still measures the WHOLE invocation, prelude included,
    because that is the wall clock the gate really spent; `tests_began_after_s` names the split.

    `lock_wait` is the flock ceiling in seconds (default `_LOCK_WAIT_S`). It is DEFERRED to call
    time rather than bound as a default, because the constant is defined below with the flock
    explanation it belongs to. Two things it must not do, and does not:
    * eat the test clock — it is added to the PRELUDE allowance, never to the testing deadline,
      so pytest gets its whole deadline after acquiring the lock. A raised ceiling can therefore
      push one stage past its share of a release budget while BLOCKED; the budget check between
      stages still bounds the gate, and the stage's own `seconds` includes the wait, which is
      the truth.
    * lie about itself — the ceiling quoted by `_not_a_red` is this value, not a constant that
      drifted from it. Until 2026-10-28 the command hardcoded `-w 30` and never read
      `_LOCK_WAIT_S` at all, so the two were free to disagree and the explanation would have
      named a ceiling that was not the one that gave up.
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
    # What the stage spent BEFORE its first test — the flock wait, collection, the memory wait.
    # Recorded because it was invisible: R3606's ui stage lost 1,200 of its 1,830 s this way and
    # the verdict said only `timed_out`. `None` means no test ever started, which is the loudest
    # reading of all.
    verdict['tests_began_after_s'] = (round(began - (time.time() - elapsed), 1)
                                      if began else None)
    # D226: the peak travels in the stage verdict too, so a gate's own result file answers
    # "how close to the ceiling was this?" without a second read of the record.
    if memory:
        verdict['memory'] = {k: memory[k] for k in
                             ('peak_bytes', 'peak_pct_of_limit', 'covers_stage_work')
                             if k in memory}
        # The kernel killing a worker is the one memory reading that changes what the verdict
        # MEANS, so it travels in the verdict and not only in the evidence file. On 2026-12-24
        # a fast stage lost five workers to `oom_kill` and reported `verdict: timeout` with
        # `failed: []`: everything a reader needed was in `memory-peaks.jsonl`, which the
        # verdict never pointed at. `peak_pct_of_limit` does not predict this (that stage held
        # a LOWER share than the three gates before it, which took no kills at all) and
        # `held_pct_of_limit` did not either — only this counter names it.
        if killed := (memory.get('events_during_stage') or {}).get('oom_kill'):
            verdict['memory']['oom_kill'] = killed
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
#: 4 = usage error (a path that does not exist, a bad flag), 5 = nothing collected. Both arrive
#: as a non-zero exit with an EMPTY failure list, which reads exactly like a red whose output
#: was lost — and a gate that cannot tell a wrong filename from broken code is the signal decay
#: F506/F523 describe, in the instrument that is supposed to detect it. Cost four turns of
#: self-audit:20260923-023610 to `tests/test_inbox.py`, a file this repo does not have.
_NOT_RED = {3: 'pytest raised an INTERNAL error (exit 3) — it never ran your tests',
            4: 'pytest usage error (exit 4) — a test path that does not exist, or a bad flag',
            5: 'pytest collected NO tests (exit 5) — the selection matched nothing'}

#: An exit 3 a CHILD run hits and a parent never does: `pytest_rerunfailures` opens a status
#: socket (`ServerStatusDB.__init__` → `sock.bind(("127.0.0.1", 0))`) and a child's sandbox
#: denies the bind, so pytest dies before collection with zero tests run. Exit 3 is also the
#: shape of a memory-admission refusal, which is how `scheduler-builder`'s two children
#: mis-diagnosed it as a memory problem and spent turns on it (R3872, 2026-11-30). The flags
#: below are the workaround they proved: disabling the plugin alone then trips this repo's
#: strict config on its own `reruns` key, so the warning filter travels with it.
_BIND_DENIED = ('rerunfailures', 'ServerStatusDB', 'sock.bind', 'bind(')
_BIND_ADVICE = ('This is NOT a red and NOT a memory refusal: the rerun plugin could not open '
                'its status socket, which a CHILD run\'s sandbox denies and a parent allows. '
                'Append `-p no:rerunfailures -W ignore::pytest.PytestConfigWarning` (the '
                'second flag is needed too — pyproject\'s `reruns` key is then unknown). '
                'Nothing is narrowed by it: the selection runs without the rerun shield, so a '
                'real flake reads as a failure and wants one serial re-run.')

#: `flock -w N` exits 1 WITHOUT running the command when the lock is still held. That is the
#: same exit code a failing suite gives, and pytest never starts — so the verdict is
#: `exit_code 1, failed [], log 0 bytes`, which reads as a red whose output vanished. The tells
#: are together decisive: an empty log AND a duration at the flock ceiling. A concurrent gate on
#: this box is the normal cause (a detached release gate holds the lock for ~30 min), and the
#: right response is to WAIT, never to go looking for a regression.
_LOCK_WAIT_S = 30


def _reselectable(nodeid):
    """Strip the parametrization suffix that pytest reports but cannot re-select on.

    The browser suite is parametrized over its browser fixture, so a failure comes back as
    `tests/ui/test_reported_ui.py::test_x@browser`. Handing that back to pytest is a USAGE
    ERROR — `not found: ...::test_x@browser` — and pytest exits 4 having run nothing, which
    the caller cannot tell from a clean serial re-run. Measured on
    self-audit:20260926-000405: the gate reported `flaky` with flake_ratio 1.0 for a node that
    fails serially, alone, in 66.8s. The `::`-separated part is the address; the `@suffix` is
    a label the parallel plugin appends to it.
    """
    node, sep, _label = str(nodeid).rpartition('@')
    return node if sep and '::' in node else str(nodeid)


def _crash_only(stage):
    """True when a stage's non-zero exit is explained ENTIRELY by crashed workers.

    Strict on purpose: a crashed worker releases the candidate only when the gate's own ledger
    accounts for every other node. One real reported failure, or one node that reached no
    verdict anywhere, and this is False — the stage goes back down the ordinary ladder, where
    a failure still has to survive the serial re-run before it may be called flaky. A timeout
    is never crash-only either: the stage was cut off, so its ledger is incomplete by
    definition and `unfinished` means something different there.
    """
    return bool(stage.get('crashed')) and not (stage['failed'] or stage['unfinished']
                                               or stage['timed_out'])


def _not_a_red(code, failed, log_path, lock_wait=None):
    """A one-line explanation when a non-zero exit is NOT a failing candidate, else ''.

    Reads the log's own last words for the reason, because pytest names it precisely
    (`ERROR: file or directory not found: tests/test_inbox.py`) and the caller otherwise has
    an empty `failed` list and nothing to act on.

    `lock_wait` is the ceiling THIS invocation used, so the lock explanation quotes the number
    that actually gave up rather than the default — a caller that passed `--lock-wait 1500` and
    is told "still held after 30s" would go looking for a second gate that had already finished.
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
    # The one exit-3 cause a reader cannot guess: name the plugin and the flags that clear it,
    # because the alternative is a lost turn per child (R3872).
    if code == 3 and any(needle in body for needle in _BIND_DENIED):
        return f'{reason}. {tail} {_BIND_ADVICE}'.strip()
    return f'{reason}. {tail}'.strip() if tail else reason


def _quality(root, env, python):
    started = time.monotonic()
    bin_dir = Path(python).parent
    # `--no-cache` is NOT a preference. ruff's cache is keyed on file content + config and is
    # SHARED across every worktree on this box, so without it this stage reports whatever the
    # box happens to hold: on 2026-10-25 it printed `All checks passed!` over a tree whose own
    # fast stage then failed `test_ruff_clean` with E501 at engine/harness.py:184 (R2925), and
    # in 0.440.1 the opposite direction let an I001 reach main. A builder arms a 25-minute
    # release gate on this verdict, so an unearned green here costs a whole cycle. The 464-file
    # tree lints in under a second either way — there is no cost argument for the cache.
    for command in ([str(bin_dir / 'ruff'), 'check', '--no-cache'], [str(bin_dir / 'mypy')]):
        result = subprocess.run(command, cwd=root, env=env, check=False)
        if result.returncode:
            return dict(stage='quality', exit_code=result.returncode, timed_out=False,
                        seconds=round(time.monotonic() - started, 1), failed=[command[0]],
                        unfinished=[], log='', progress='')
    return dict(stage='quality', exit_code=0, timed_out=False,
                seconds=round(time.monotonic() - started, 1), failed=[],
                unfinished=[], log='', progress='')


def _release(root, env, evidence, stamp, first, budget, python, lock_wait=None):
    """Quality → fast → ui, then ONE serial re-run of whatever FAILED, under one deadline.

    The serial re-run is the whole reason this is one call and not three: 83% of this gate's
    browser reds have been load flakes under `-n auto`, and only the gate itself may call a
    failure flaky — a re-run the model performs by hand is a second opinion, not evidence.
    Since D173 the fast stage gets the same treatment (it runs under `-n auto` too, so it has
    the same load exposure); `quality` never does, because a lint failure is deterministic.

    `budget` is the whole gate's wall clock: RELEASE_DEADLINE attached, DETACHED_DEADLINE
    detached. The browser stage is the one that no longer fits an attached gate, so it is
    refused BEFORE it starts when the remaining time is under UI_SERIAL_FLOOR_S — a refusal
    in seconds naming `--detach` beats a `timeout` verdict bought with 20 minutes.
    """
    ends = time.monotonic() + budget
    stages, flaky, real = [], [], []
    for label in STAGES[STAGES.index(first):]:
        left = ends - time.monotonic()
        if left < 60:
            stages.append(dict(stage=label, exit_code=124, timed_out=True, seconds=0,
                               failed=[], unfinished=[], log='', progress=''))
            return 'timeout', stages, flaky, real
        if label == 'quality':
            stage = _quality(root, env, python)
        elif label == 'fast':
            stage = _pytest(root, env, evidence, stamp, 'fast',
                            min(left, STAGE_CEILING_S), ['--durations=15'],
                                python, lock_wait,
                                prelude=_prelude(left, STAGE_CEILING_S))
        else:
            if left < UI_SERIAL_FLOOR_S:
                print(f'browser stage NOT STARTED: {int(left)}s left, and the serial suite '
                      f'needs about {UI_SERIAL_FLOOR_S}s. Re-run the gate with --detach '
                      f'(it outlives the action) or, if quality and fast are already green '
                      f'on this tree, with --detach --from ui.', flush=True)
                stages.append(dict(stage='ui', exit_code=124, timed_out=True, seconds=0,
                                   failed=[], unfinished=[], log='', progress=''))
                return 'timeout', stages, flaky, real
            code, text = _sidecar_preflight(root, env, evidence, stamp, python)
            print(text, flush=True)
            if code == MISSING_CREDENTIAL:
                # D148-B: an absent credential says NOTHING about the candidate, so it must not
                # return the word a real regression returns. `unavailable` is its own verdict:
                # quality and fast still carry their real results, and the reader is told which
                # stage never ran rather than being handed a red to disbelieve.
                stages.append(dict(stage='ui-preflight', exit_code=code, timed_out=False,
                                   seconds=0, failed=[], unfinished=['ui'],
                                   log=str(evidence / f'{stamp}.preflight.log'), progress=''))
                return 'unavailable', stages, flaky, real
            if code:
                stages.append(dict(stage='ui-preflight', exit_code=code, timed_out=False,
                                   seconds=0, failed=['sidecar'], unfinished=[],
                                   log=str(evidence / f'{stamp}.preflight.log'), progress=''))
                return 'red', stages, flaky, real
            ui_left = ends - time.monotonic()
            stage = _pytest(root, env, evidence, stamp, 'ui',
                            min(ui_left, STAGE_CEILING_S),
                            ['-m', 'ui', '--durations=15'], python, lock_wait,
                            prelude=_prelude(ui_left, STAGE_CEILING_S))
        stages.append(stage)
        if stage['timed_out']:
            return 'timeout', stages, flaky, real
        if not stage['exit_code']:
            continue
        if _crash_only(stage):
            # R2574, operator ruling (a) 2026-10-15: classify this before anything else, because
            # a crashed worker is the ONE non-zero exit whose own evidence proves the candidate
            # sound — the node passed on another worker in the same session. The verdict it used
            # to get was `red` with three empty lists, which the builder's restore-first rule
            # obeyed twice over a release that was never broken.
            print(stage['crash_note'], flush=True)
            flaky += [node for _worker, node in stage['crashed']]
            continue
        if problem := stage.get('invocation_error'):
            # pytest never ran what it was asked for — a bad path or flag (exit 4/5), or the
            # shared lock still held at the ceiling (flock exit 1, empty log). The usage block
            # has always SAID this "is not a red", and `_not_a_red` has always detected it, but
            # the verdict was composed as one anyway: no failures and no unfinished nodes, so it
            # fell through to the red return below. That cost a release on 2026-11-10 — the
            # 30 s lock wait expired while another gate was hung, and the re-arm guard (which
            # keys on the word `red`) then refused every subsequent arming over the tree,
            # demanding a restore of three green fixes a check had never looked at. Same class
            # as `_crash_only` and the unresolved-node branch above: an exit code that says
            # nothing about the candidate must not return the word a regression returns.
            print(f'{label}: {problem}', flush=True)
            return 'timeout', stages, flaky, real
        if not stage['failed'] and stage['unfinished']:
            # Started somewhere, resolved nowhere: nothing is KNOWN about these nodes, which is
            # D148-B's own rule — `timeout` (re-run the stage with --from), never a red the
            # caller must disbelieve. R2574 point 3 asks for exactly this shape.
            print(f'{label}: exit {stage["exit_code"]} with no reported failure and '
                  f'{len(stage["unfinished"])} node(s) left unresolved — re-run this stage '
                  f'(--from {label}); nothing is known about the candidate from it.', flush=True)
            return 'timeout', stages, flaky, real
        if (label not in RERUN_MARKER or not stage['failed']
                or len(stage['failed']) > MAX_RERUN):
            return 'red', stages, flaky, real
        # D173 (operator, 2026-10-09, option c): the serial re-run is no longer the browser
        # stage's privilege. The FAST stage runs under `-n auto` too, so it has the same load
        # exposure, and a fast-stage flake cost the builder a whole cycle AND its one allowed
        # rebuild (R2308/R2309): R2189 sat restored instead of shipped. The marker comes from
        # the stage, so each stage re-runs its own selection and neither borrows the other's.
        rerun = _pytest(root, env, evidence, stamp, f'{label}-serial', ends - time.monotonic(),
                        ['-n', '0', *RERUN_MARKER[label], '--durations=15',
                         *(_reselectable(n) for n in stage['failed'])], python, lock_wait)
        stages.append(rerun)
        if rerun['timed_out']:
            return 'timeout', stages, flaky, real
        # F565: the serial re-run is the ONLY evidence allowed to downgrade a failure to a flake,
        # so a re-run that never ran the tests proves nothing about them. Its `failed` list comes
        # back empty for the same reason a GREEN one does — which is how a hard red became
        # `flaky`, the one non-green verdict a caller releases on. An invocation error
        # (exit 4/5 with no recorded failure) therefore keeps the parallel stage's reds REAL.
        if rerun.get('invocation_error'):
            return 'red', stages, flaky, [*real, *stage['failed']]
        stage_real = [n for n in stage['failed'] if _reselectable(n) in rerun['failed']]
        real += stage_real
        flaky += [n for n in stage['failed'] if n not in stage_real]
        if stage_real:
            # A failure that REPRODUCES serially is the candidate's, so stop here: the later
            # stages would gate a tree that is already going to be restored.
            return 'red', stages, flaky, real
        # R2895 (scheduler-builder, 2026-10-24): a CLEARED flake must CONTINUE the loop. This
        # `continue` used to be `return 'flaky'` from inside the stage loop, so a flaky FAST
        # stage skipped the browser stage entirely and `flaky` — which the builder's own rules
        # release on — came back over a tree whose console had never been exercised. It shipped
        # 0.448.0 with two `static/` items that way. Only `red`, `timeout` and `unavailable`
        # may leave this loop early now; `green` and `flaky` are both decided after `ui`.
        continue
    return ('flaky' if flaky else 'green'), stages, flaky, real


#: The modes `--detach` can actually start. `quality` is absent because it finishes in under a
#: second — detaching it would cost a poll turn to learn what the call already returned — and
#: `status` is the poll itself. A flag accepted and not honoured is worse than one refused: the
#: caller plans around a detach that never happened, and the attached run then dies at the
#: action's own 300s cap with no mention of `--detach` (F651, measured twice in
#: self-audit:20261009-223818 — a `tests` run needs ~365s on this tree).
DETACHABLE = ('release', 'tests')

#: How often a `status --wait` poll re-stats the verdict file. The gate it waits on takes
#: minutes, so this trades at most this many seconds of latency for a near-idle wait.
_WAIT_POLL_S = 15.0


def _spawn_detached(root, evidence, stamp, first, python, mode='release', args=(),
                    lock_wait=None):
    """Re-run THIS script for the same tree in a session of its own and return at once.

    The gate's wall clock is now longer than a `script` action may last, so the work has to
    outlive the call that starts it. The child writes the same `<stamp>.result.json` the
    attached path does, so `status` reads one shape whichever way the gate was started —
    which is what lets `tests` detach too: its result file is written by the same code.
    """
    command = [sys.executable, str(Path(__file__).resolve()), str(root), mode,
               '--stamp', stamp, '--python', python]
    if mode == 'release':
        command += ['--from', first, '--budget', str(DETACHED_DEADLINE)]
    # The CHILD is the process that competes for the lock, so the ceiling has to travel with it:
    # `--detach --lock-wait 1500` on the parent otherwise armed a child that gave up after 30 s,
    # and the caller would read a lock refusal it thought it had bought its way out of. Added
    # before the pytest passthrough so a forwarded `-k` cannot swallow it.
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
    FAILURE flaky — that remains the release gate's privilege alone (D148-B: and a stage that
    could not run is `timeout`, never red, because nothing is known about it).

    A crashed worker is not a reported failure and needs no re-run to classify: the ledger
    already holds another worker's PASS for the same node, which is evidence rather than a
    second opinion. The fast suite runs under `-n auto` here exactly as it does in a release
    gate, so it has the same exposure, and a tests-mode gate is what self-audit commits
    behind — leaving the classification out of this half would keep the F693/R2574 blind spot
    in the instrument it gates its own work with.
    """
    if _crash_only(stage):
        return 'flaky'
    if stage['timed_out'] or stage['unfinished']:
        return 'timeout'
    return 'red' if stage['exit_code'] else 'green'


def _status(evidence, stamp, wait=0):
    """Read a detached gate's verdict, or say what it is still doing. Exit codes match the
    attached gate exactly, so a caller reads one contract: 0 release, 1 restore, 2 unfinished.

    `unavailable` (D148-B) lands on 2 with `timeout`: both mean a stage did not run, so nothing
    is known about it — which is the opposite of 1, where something IS known and it is bad.

    `wait` seconds BLOCKS for the verdict instead of answering about this instant. A detached
    release gate runs ~30 minutes while each poll returns immediately, so its callers spent a
    turn per poll — 123 of them across five scheduler-builder runs, that routine's single most
    frequent action (R2663). Waiting changes no verdict and no exit code: the loop only decides
    WHEN the same answer is read, and an elapsed wait falls through to the running report below,
    because a wait that learned nothing must not look like a gate that passed.
    """
    result = evidence / f'{stamp}.result.json'
    if wait > 0:
        deadline = time.monotonic() + wait
        while not result.exists() and time.monotonic() < deadline:
            # Coarse on purpose: the thing being awaited takes minutes, so a tight poll would
            # only spin. Capped by the remaining wait so `--wait 5` cannot overshoot to 15.
            time.sleep(min(_WAIT_POLL_S, max(0.0, deadline - time.monotonic())))
    if result.exists():
        summary = json.loads(result.read_text())
        print(json.dumps(summary, indent=2), flush=True)
        return {'green': 0, 'flaky': 0, 'red': 1}.get(summary['verdict'], 2)
    seen = sorted(evidence.glob(f'{stamp}-*.progress.jsonl'), key=lambda f: f.stat().st_mtime)
    finished = 0
    for progress in seen:
        for line in progress.read_text().splitlines():
            try:
                finished += 1 if json.loads(line)['event'] == 'finish' else 0
            except ValueError:  # a row cut off mid-write is absent evidence, never a crash
                continue
    # R3167 (scheduler-builder, 2026-11-02): the stage the gate is IN is the one whose LOG is
    # newest. A log is opened when a stage STARTS; a progress file appears only once pytest has
    # begun reporting tests. Naming the newest PROGRESS file therefore named the last stage
    # that actually ran, so a gate blocked between stages read as "still running the fast
    # stage" — 6 polls and 28 minutes of a release window spent establishing that.
    logs = sorted((p for p in evidence.glob(f'{stamp}-*.log')
                   if not p.name.endswith('.preflight.log')),
                  key=lambda f: f.stat().st_mtime)
    stage = (logs[-1].name.split('-')[-1].split('.')[0] if logs else
             seen[-1].name.split('-')[-1].split('.')[0] if seen else 'starting')
    report = dict(verdict='running', stamp=stamp, stage=stage, tests_finished=finished)
    if logs and not logs[-1].stat().st_size:
        # An empty log on the stage in progress means pytest has not written one byte, which
        # on this box means one thing: it is waiting on `flock /tmp/rsched-gates.lock`, which
        # every gate and every ad-hoc `tests` call serializes on. `tests_finished` belongs to
        # the stage BEFORE this one, so say what this stage is doing instead of letting that
        # count read as progress.
        report['blocked'] = ('this stage has produced no output yet — pytest is waiting for '
                             'the /tmp/rsched-gates.lock held by another gate or test run on '
                             'this box' + _lock_holder())
    print(json.dumps(report, indent=2), flush=True)
    return 2


def _lock_holder():
    """`, held by pid N (<cmdline excerpt>)` for whoever holds the gate lock, or ''.

    R3167 asked for this by name: when the builder's release stalled, "nothing about the lock
    said who held it" and the diagnosis took reading /proc by hand. Read from /proc alone (no
    psutil, no shell — the same constraint the offline checks' process reader works under), and
    entirely best-effort: a waiter that cannot identify the holder still gets the sentence
    saying it is blocked, which is the part that was missing.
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


def _print_rerun_verdict(flaky, real, crashed=()):
    """Say which failures the serial re-run cleared and which it reproduced, BY NODE.
    The ratio alone cannot be acted on; the names can — and only the gate may call one flaky.

    A node released because its WORKER died is labelled as that, never as a `load-flake`: the
    words would claim a serial re-run that never ran, and the two need different responses
    (a load flake says the box was busy; a crashed worker says a process died under it).
    """
    for node in flaky:
        label = 'worker-crash' if node in crashed else 'load-flake '
        print(f'{label} {node}', flush=True)
    for node in real:
        print(f'real        {node}', flush=True)


def _run_release(root, env, evidence, stamp, args):
    """The whole release gate, which ALWAYS ends by writing its result file.

    A detached gate has no caller watching its exit code, so an exception — a bad `--python`,
    an unreadable tree, a full evidence dir — would otherwise leave `status` answering
    `running` forever over a process that died in its first second. Anything that escapes the
    stages is a `red` verdict naming itself, which is what the caller's restore-first rule
    already knows how to act on.
    """
    # WHICH BYTES, read BEFORE the first stage: a commit made while the gate runs would
    # otherwise be recorded as the gated head, and a tree dirty at the start but committed
    # meanwhile would record clean — either way the merge would accept bytes no stage saw.
    identity = _identity(root)
    try:
        print(f'Verified source: {_verify_tree(root, env, args.python)} '
              f'(interpreter {args.python})', flush=True)
        verdict, stages, flaky, real = _release(root, env, evidence, stamp, args.first,
                                                args.budget, args.python,
                                                getattr(args, 'lock_wait', None))
    except Exception as exc:      # a dead gate must still leave a verdict
        verdict, flaky, real = 'red', [], []
        stages = [dict(stage='gate', exit_code=1, timed_out=False, seconds=0,
                       failed=[f'{type(exc).__name__}: {exc}'], unfinished=[],
                       log='', progress='')]
    if moved := _identity_moved(identity, _identity(root)):
        verdict = 'red'
        stages = [*stages, dict(stage='gate', exit_code=1, timed_out=False, seconds=0,
                                failed=[moved], unfinished=[], log='', progress='')]
    # R2574 point 4: the dead worker and its node belong in the PAYLOAD, not only in a
    # 1,187-line log. A builder reads `verdict` and then `crash_note`, and knows at once that
    # the gate accounted for the exit itself.
    crashed = [pair for stage in stages for pair in (stage.get('crashed') or [])]
    notes = [stage['crash_note'] for stage in stages if stage.get('crash_note')]
    summary = dict(verdict=verdict, stages=stages, flaky=flaky, real_failures=real,
                   flake_ratio=(round(len(flaky) / (len(flaky) + len(real)), 2)
                                if flaky or real else None),
                   crashed=crashed,
                   # `mode`, `root` and `dirty` are what `_restore_gate` keys on: WHICH tree
                   # this verdict was about, and exactly which paths it was given. Written on
                   # every verdict, not only red, so the record never depends on the gate
                   # having predicted its own outcome. `commit`, `dirty` and `gate_script`
                   # are what the merge keys on — WHICH bytes this verdict covered, judged by
                   # which gate — and they are the PRE-STAGE reading, so they describe the
                   # bytes the stages saw. `stages_run` is which tiers actually ran: a gate
                   # resumed with `--from ui` is a release verdict over ONE stage.
                   mode='release', root=str(root), **identity,
                   stages_run=sorted({str(s.get('stage')) for s in stages} & set(STAGES)))
    if notes:
        summary['crash_note'] = ' | '.join(notes)
    for stage in stages:
        if stage['exit_code'] and stage['log']:
            print(Path(stage['log']).read_text()[-16000:], flush=True)
    _print_rerun_verdict(flaky, real, {node for _worker, node in crashed})
    print(json.dumps(summary, indent=2), flush=True)
    # Written LAST, because `status` treats its existence as "this gate is finished".
    (evidence / f'{stamp}.result.json').write_text(json.dumps(summary, indent=2))
    # Distinct exit codes, because the caller's restore-first rule keys on 'red' and a
    # timeout is not a failing candidate: 0 release, 1 restore, 2 unfinished (re-run --from).
    return {'green': 0, 'flaky': 0, 'red': 1}.get(verdict, 2)


def _record_attached(evidence, stamp, root, stage, verdict=None, deliberate=False,
                     identity=None):
    """Write a quality or tests verdict the way a release writes its own: with the `mode`,
    `root` and `dirty` the restore guard keys on, so a red here refuses the next arming until
    its restore is witnessed (F1003) — unless it is a `deliberate` red-first proof. Returns the
    summary written.

    `identity` is the caller's PRE-STAGE reading of which bytes were judged; without one it is
    read here, which is right only for a caller that did not run a stage.
    """
    summary = dict(stage, verdict=verdict or ('red' if stage['exit_code'] else 'green'),
                   stages=[stage], mode=stage['stage'], root=str(root),
                   deliberate=deliberate, **(identity or _identity(root)),
                   stages_run=[stage['stage']] if stage['stage'] in STAGES else [])
    (evidence / f'{stamp}.result.json').write_text(json.dumps(summary, indent=2))
    return summary


class _Parser(argparse.ArgumentParser):
    """A bad CALL SHAPE exits 3, not argparse's default 2.

    The gate's verdict codes are 0 release / 1 restore / 2 unfinished, and `status` returns 2
    for a poll that found the gate still running. argparse's usage error used the SAME 2, so a
    caller could not tell "the gate is still working" from "you called me wrong" by exit code —
    and a poll in progress is not an error (F648; it cost self-audit:20261008-223143 two turns
    and misled the next run twice). The verdict codes are a published contract that
    scheduler-builder's delegate reads, so the usage error is what moves.
    """

    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write(f'{self.prog}: error: {message}\n')
        raise SystemExit(3)


def main():
    parser = _Parser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('mode', choices=('release', 'quality', 'tests', 'status'))
    parser.add_argument('--from', dest='first', choices=STAGES, default='quality',
                        help='release: skip stages already green in this candidate')
    parser.add_argument('--detach', action='store_true',
                        help='release: run beyond the action deadline; poll with `status STAMP`')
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
                             'while another gate holds the lock (R2995)')
    # Everything argparse does not recognise is pytest's, and it is collected this way rather
    # than by a REMAINDER positional: REMAINDER starts at the first token after `mode` and
    # swallowed every flag of our own that followed it, so `release --from ui` — the exact
    # re-run prescribed after a `timeout` — had always run from `quality`.
    args, pytest_args = parser.parse_known_args()
    args.args = pytest_args
    root = args.root.resolve(strict=True)
    if not (root / 'src/rsched').is_dir():
        parser.error('ROOT must contain src/rsched')
    evidence = _evidence_dir()
    stamp = args.stamp or f'{time.time_ns()}-{args.mode}'

    if args.mode == 'status':
        if not args.stamp:
            parser.error('status needs --stamp <the stamp --detach printed>')
        if args.wait < 0:
            parser.error('--wait takes a non-negative number of seconds')
        return _status(evidence, args.stamp, wait=args.wait)

    if args.wait:
        # Same reasoning as --detach's refusal below: the gate modes BLOCK already, so a wait
        # accepted here would be a flag that changed nothing while the caller planned around it.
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

    # From here on this process can own pytest children, so a termination must reap them
    # (F652). Installed after every call-shape error above has had its chance to exit 3, and
    # not in `status` mode, which spawns nothing and only reads a file.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _reap_live_groups)
    env = _env(root)
    # The restore rule, enforced (operator, 2026-10-25). Checked BEFORE the detached spawn so a
    # refusal costs a second rather than a 25-minute child, and before the attached release for
    # the same reason. `quality` and `tests` are where a restore gets WITNESSED: they call the
    # same function for its marker side effect and are never refused by it, so the way through a
    # red is always a cheap call and never a blocked routine.
    if args.mode == 'release':
        if refusal := _restore_gate(evidence, root):
            print(json.dumps(refusal, indent=2), flush=True)
            return 1
    elif args.mode in ('quality', 'tests'):
        _restore_gate(evidence, root)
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
        identity = _identity(root)          # which bytes, read before the stage touches them
        stage = _quality(root, env, args.python)
        _record_attached(evidence, stamp, root, stage, identity=identity)
        return stage['exit_code']

    identity = _identity(root)              # which bytes, read before the stage touches them
    code, text = (0, '')
    if _selects_browser(args.args):
        code, text = _sidecar_preflight(root, env, evidence, stamp, args.python)
        print(text, flush=True)
        if code:
            return code
    # A DETACHED tests run has no caller watching its exit code either, so it needs the same
    # always-write-a-verdict shape `_run_release` has: a gate that dies in its first second
    # would otherwise leave `status` answering `running` forever (F651's own lesson).
    try:
        stage = _pytest(root, env, evidence, stamp, 'tests', args.deadline, args.args,
                        args.python, args.lock_wait, prelude=MEM_WAIT_CEILING_S)
    except Exception as exc:      # a dead gate must still leave a verdict
        stage = dict(stage='tests', exit_code=1, timed_out=False, seconds=0,
                     failed=[f'{type(exc).__name__}: {exc}'], unfinished=[],
                     log='', progress='')
    # `verdict` and `stages` are the keys `_status` reads, so a detached tests gate is polled
    # by exactly the call a detached release gate is.
    summary = _record_attached(evidence, stamp, root, stage, verdict=_tests_verdict(stage),
                               deliberate=args.red_first, identity=identity)
    if stage['log']:
        print(Path(stage['log']).read_text()[-16000:], flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return stage['exit_code']


if __name__ == '__main__':
    sys.exit(main())
