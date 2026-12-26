"""The release gate (`deploy/gate/`), driven offline: which stage re-runs and to which verdict,
when a red refuses the next arming, and how the lock, the deadline, the evidence and the browser
container are reached — with pytest itself faked, so the DISPATCH is pinned and never the suite.
"""
import contextlib
import importlib.util
import io
import itertools
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

#: A real tree containing `src/rsched`, because `main()` resolves ROOT strictly and refuses
#: anything else — the checks below exercise the dispatch, never the suite. It is the checkout
#: this test module sits in.
SCHEDULER = Path(__file__).resolve().parents[2]
GATE = SCHEDULER / 'deploy' / 'gate'
#: The lock path is a contract with every other gate caller on the box, so it is pinned as a
#: literal here rather than read back from the module under test.
GATE_LOCK = '/tmp/rsched-gates.lock'  # noqa: S108 — a box-wide lock, not temp-file handling


@pytest.fixture(autouse=True)
def _a_gate_of_its_own(monkeypatch, tmp_path):
    """Every `main()` call writes its evidence under tmp_path, and the handlers a spawning mode
    installs are put back afterwards: the gate would otherwise write (and PRUNE) the checkout's
    real evidence dir and leave its reaper as the test worker's SIGTERM handler."""
    monkeypatch.setenv('AUDIT_GATE_EVIDENCE', str(tmp_path / 'gate-evidence'))
    held = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    yield
    for sig, handler in held.items():
        signal.signal(sig, handler)


def _run(group, *args):
    """Run one group of named checks and fail with EVERY check that did not hold, by name."""
    rows = []

    def ok(name, cond, detail=''):
        rows.append((name, bool(cond), detail))

    group(*args, ok)
    assert rows, 'the group recorded no check at all'
    failed = [f'{name}: {detail}' for name, passed, detail in rows if not passed]
    assert not failed, '\n'.join(failed)


def _main(mod, argv):
    """Call the gate's `main()` with an argv and return its exit code, whether it returned
    one or raised SystemExit (which is how a call-shape error leaves)."""
    old = sys.argv
    sys.argv = ['candidate_gate', *argv]
    try:
        return mod.main()
    except SystemExit as exc:
        return exc.code
    finally:
        sys.argv = old


def _load():
    spec = importlib.util.spec_from_file_location('cg', GATE / 'candidate_gate.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _descendants(pid):
    """Every live descendant pid of `pid`, from /proc alone (no psutil, no shell)."""
    kids = {}
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
            kids.setdefault(int(fields[1]), []).append(int(entry.name))
        except (OSError, IndexError, ValueError):
            continue
    found, stack = [], [pid]
    while stack:
        for child in kids.get(stack.pop(), []):
            found.append(child)
            stack.append(child)
    return found


def _f652_checks(mod, ok):
    """F652: a TERMINATED gate must take its pytest children with it, or they keep the shared
    gate lock (/tmp/rsched-gates.lock) and the NEXT gate — the builder's release included —
    gets `exit 1, failed [], empty log` after the 30 s flock ceiling.

    Driven through a REAL subprocess gate, for two reasons: the whole defect is that a process
    survived a signal, which a mocked Popen cannot be wrong about; and the reaper re-raises the
    signal to keep the exit status honest, so anything calling it in-process dies with it.
    """
    # Whether the SHARED lock was already held before this check started. It is one lock for
    # the whole box, so another routine's legitimate release gate holds it exactly as an orphan
    # would — and the lock assertion below cannot tell the two apart. A check that reds on a
    # healthy box teaches its reader to disbelieve it, so it reports "could not prove" then.
    held_before = subprocess.run(['flock', '-n', GATE_LOCK, 'true'],
                                 capture_output=True, check=False).returncode != 0

    # A gate that will sit in pytest long enough to be killed mid-stage. `-k` matching nothing
    # would exit 5 at once, so it collects the real suite and runs one slow module.
    gate = subprocess.Popen(
        [sys.executable, str(GATE / 'candidate_gate.py'), str(SCHEDULER), 'tests',
         '--python', sys.executable, 'tests/engine/assists/test_assists.py', '-x'],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    kids = []
    for _ in range(100):                      # up to ~10 s for pytest to actually be running
        kids = _descendants(gate.pid)
        if len(kids) >= 2:                    # flock + python -m pytest
            break
        if gate.poll() is not None:
            break
        time.sleep(0.1)
    spawned = list(kids)
    gate.terminate()                          # exactly what the engine does to a killed gate
    try:
        gate.wait(timeout=20)
    except subprocess.TimeoutExpired:
        gate.kill()
        gate.wait(timeout=10)
    survivors = []
    for _ in range(60):                       # the reaper's SIGTERM needs a moment to land
        survivors = [p for p in spawned if Path(f'/proc/{p}').exists()]
        if not survivors:
            break
        time.sleep(0.1)
    for stray in survivors:                   # never leave this box worse than we found it
        try:
            os.kill(stray, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    ok('f652_a_terminated_gate_leaves_no_pytest_child_alive',
       bool(spawned) and not survivors,
       f'spawned={spawned} survivors={survivors} '
       + ('— no child was ever seen, so this check proved nothing' if not spawned else ''))

    # The lock must be FREE afterwards: that is the consequence the finding is about, and it is
    # observable independently of which pids died. `flock -n` exits 1 while it is held — by an
    # orphan of the killed gate, OR by any other gate on this box, which is why a lock that was
    # already held when this check began proves nothing either way.
    free = subprocess.run(['flock', '-n', GATE_LOCK, 'true'],
                          capture_output=True, check=False).returncode
    if held_before:
        ok('f652_the_gate_lock_is_free_after_the_kill', True,
           'another gate held /tmp/rsched-gates.lock before this check ran, so a held lock '
           'cannot be attributed to an orphan — the child-survival check above is the one that '
           'decides F652 here')
    else:
        ok('f652_the_gate_lock_is_free_after_the_kill', free == 0,
           f'flock -n exit={free} (1 = still held by an orphan)')

    # The registry itself: the reaper empties it, and a stale pid in it cannot raise — a stage
    # that finished and discarded its pid races a signal arriving microseconds later.
    mod._LIVE_GROUPS.add(999_999)
    stale = None
    try:
        mod._kill_live_groups()               # the PURE half: no re-raise, safe in-process
    except BaseException as exc:              # SystemExit counts as a raise too
        stale = f'{type(exc).__name__}: {exc}'
    finally:
        mod._LIVE_GROUPS.clear()
    ok('f652_a_stale_pid_does_not_raise_and_clears_the_registry',
       stale is None and not mod._LIVE_GROUPS, f'error={stale} live={mod._LIVE_GROUPS}')

    # `status` spawns nothing, so a poll — the call every caller runs most often — must leave
    # the process's signal disposition alone.
    before = signal.getsignal(signal.SIGTERM)
    _main(mod, [str(SCHEDULER), 'status', '--stamp', 'f652-no-such-stamp'])
    ok('f652_status_installs_no_handler', signal.getsignal(signal.SIGTERM) is before,
       f'before={before!r} after={signal.getsignal(signal.SIGTERM)!r}')

    # THE DISCRIMINATING PIN: a mode that CAN own pytest children installs the handler. The
    # subprocess check above cannot carry this claim on its own — it kills its own strays in
    # cleanup, so it stays green even with the install removed. Asserting the DISPOSITION is
    # what actually fails when the install goes.
    outer = signal.getsignal(signal.SIGTERM)
    spawned_detached = []
    real_spawn = mod._spawn_detached
    mod._spawn_detached = lambda *a, **k: (spawned_detached.append(1) or 'STAMP')
    try:
        _main(mod, [str(SCHEDULER), 'tests', '--detach', '-q'])
        installed = signal.getsignal(signal.SIGTERM)
    finally:
        mod._spawn_detached = real_spawn
        signal.signal(signal.SIGTERM, outer)
    ok('f652_a_spawning_mode_installs_the_reaper',
       installed is mod._reap_live_groups and spawned_detached,
       f'SIGTERM handler after main()={installed!r} (want _reap_live_groups)')


def _stage(label, exit_code=0, failed=(), **kw):
    out = dict(stage=label, exit_code=exit_code, timed_out=False, seconds=1.0,
               failed=list(failed), unfinished=[], log='', progress='')
    out.update(kw)
    return out


def _drive(mod, first, budget, pytest_results, quality_result=None, lock_wait=None):
    """Run _release with _pytest/_quality/_sidecar_preflight faked. Returns (verdict, calls).

    `pytest_results` maps the label _pytest is called with to the stage dict it returns, so a
    check states exactly what the suite did and reads back what the gate decided.
    """
    calls = []

    def fake_pytest(root, env, evidence, stamp, label, deadline, extra, python,
                    lock_wait=None, prelude=0):
        # The signature MIRRORS production's, positional for positional: when `--lock-wait`
        # was threaded through (R2995) this double red with "takes 8 positional arguments but
        # 9 were given", which is the double doing its job. A `*args` catch-all here would
        # have swallowed the change silently and left the new ceiling unpinned in every stage.
        calls.append(dict(label=label, extra=list(extra), lock_wait=lock_wait,
                          deadline=deadline, prelude=prelude))
        return pytest_results[label]

    def fake_quality(root, env, python):
        return quality_result or _stage('quality')

    mod._pytest = fake_pytest
    mod._quality = fake_quality
    mod._sidecar_preflight = lambda *a, **k: (0, 'sidecar ok')
    verdict, stages, flaky, real = mod._release(
        Path('/nonexistent'), {}, Path('/nonexistent'), 'selftest', first, budget, 'python',
        lock_wait)
    return verdict, calls, stages, flaky, real


def _red_result(evidence, stamp, root, dirty, verdict='red'):
    """Write one release result file the restore gate will read."""
    (evidence / f'{stamp}.result.json').write_text(json.dumps(
        dict(verdict=verdict, mode='release', root=str(root), dirty=list(dirty),
             stages=[_stage('fast', exit_code=1, failed=['tests/t.py::test_x'])],
             flaky=[], real_failures=['tests/t.py::test_x'])))


def _lock_wait_checks(mod, ok):
    """R2995: `--lock-wait` reaches every place the lock is taken, and changes nothing by default.

    Two of these pin an ABSENCE, which is what makes the set honest: the default must still be
    30 for every caller that never heard of the flag, and a detached child must NOT be handed a
    redundant flag when the parent used the default.
    """
    # The budget must clear UI_SERIAL_FLOOR_S or the browser stage is refused before it starts
    # (correctly) and the check would read a legitimate refusal as a ceiling that did not
    # travel. 600 did exactly that on the first run of these checks.
    results = {'quality': _stage('quality'), 'fast': _stage('fast'), 'ui': _stage('ui')}
    budget = mod.UI_SERIAL_FLOOR_S + 600

    _v, calls, *_rest = _drive(mod, 'quality', budget, results, lock_wait=1500)
    reached = {c['label']: c['lock_wait'] for c in calls}
    ok('r2995_the_ceiling_reaches_every_stage',
       reached.get('fast') == 1500 and reached.get('ui') == 1500,
       f'per-stage lock_wait={reached}')

    _v, calls, *_rest = _drive(mod, 'quality', budget, results)
    reached = {c['label']: c['lock_wait'] for c in calls}
    ok('r2995_default_release_passes_no_override',
       set(reached.values()) == {None},
       f'a release with no --lock-wait must leave it unset, got {reached}')

    # The serial re-run competes for the lock exactly as the parallel stage did, and it is the
    # one that runs LAST — after a ~30 min browser stage, when another gate is likeliest to
    # have armed. A ceiling that stopped at the stage loop would strand precisely the call the
    # verdict depends on.
    # A CLEARED flake continues the stage loop (R2895), so the ui stage runs after the serial
    # re-run and its result must be here — without it the drive dies on KeyError('ui') and the
    # check reports a crash rather than an answer.
    rerun_results = {'quality': _stage('quality'),
                     'fast': _stage('fast', exit_code=1, failed=['tests/t.py::test_x']),
                     'fast-serial': _stage('fast-serial'),
                     'ui': _stage('ui')}
    _v, calls, *_rest = _drive(mod, 'quality', budget, rerun_results, lock_wait=900)
    serial = [c for c in calls if c['label'] == 'fast-serial']
    ok('r2995_the_serial_rerun_inherits_the_ceiling',
       bool(serial) and serial[0]['lock_wait'] == 900,
       f'serial re-run call={serial}')

    sent = []
    real_popen = mod.subprocess.Popen
    mod.subprocess.Popen = lambda cmd, **kw: (sent.append(list(cmd)) or _FakeProc())
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mod._spawn_detached(Path(tmp), Path(tmp), 'stamp', 'quality', 'python',
                                mode='release', args=(), lock_wait=1500)
            mod._spawn_detached(Path(tmp), Path(tmp), 'stamp', 'quality', 'python',
                                mode='release', args=(), lock_wait=None)
    finally:
        mod.subprocess.Popen = real_popen
    ok('r2995_the_detached_child_inherits_the_ceiling',
       len(sent) == 2 and '--lock-wait' in sent[0] and '1500' in sent[0]
       and '--lock-wait' not in sent[1],
       f'child argv[0]={sent[0] if sent else None} argv[1]={sent[1] if len(sent) > 1 else None}')

    # The explanation must quote the ceiling that ACTUALLY gave up. A caller who paid for 1500 s
    # and is told "still held after 30s" goes looking for a gate that finished long ago.
    with tempfile.TemporaryDirectory() as tmp:
        empty = Path(tmp) / 'empty.log'
        empty.write_text('')
        default_msg = mod._not_a_red(1, [], empty)
        raised_msg = mod._not_a_red(1, [], empty, 1500)
    ok('r2995_the_refusal_quotes_the_ceiling_it_used',
       f'{mod._LOCK_WAIT_S}s' in default_msg and '1500s' in raised_msg
       and '--lock-wait' in default_msg,
       f'default={default_msg!r} raised={raised_msg!r}')

    # R3872: in a CHILD's sandbox `pytest_rerunfailures` cannot bind its status socket, so
    # pytest dies before collection with exit 3 — the same exit a memory-admission refusal
    # gives, which is how two of scheduler-builder's children read it as a memory problem. The
    # explanation must name the plugin and BOTH flags (disabling it alone trips the strict
    # config on `reruns`), and must NOT claim a bind denial for any other exit 3.
    with tempfile.TemporaryDirectory() as tmp:
        bind = Path(tmp) / 'bind.log'
        bind.write_text('INTERNALERROR> File "pytest_rerunfailures.py", line 1, in __init__\n'
                        'INTERNALERROR>     self.sock.bind(("127.0.0.1", 0))\n'
                        'INTERNALERROR> PermissionError: [Errno 13] Permission denied\n')
        other = Path(tmp) / 'other.log'
        other.write_text('INTERNALERROR> RuntimeError: something else entirely\n')
        bind_msg = mod._not_a_red(3, [], bind)
        other_msg = mod._not_a_red(3, [], other)
    ok('r3872_a_denied_rerun_socket_names_the_plugin_and_both_flags',
       'no:rerunfailures' in bind_msg and 'PytestConfigWarning' in bind_msg
       and 'NOT a memory refusal' in bind_msg,
       f'bind={bind_msg!r}')
    ok('r3872_another_internal_error_is_still_exit_3_without_the_plugin_advice',
       'exit 3' in other_msg and 'no:rerunfailures' not in other_msg
       and 'something else entirely' in other_msg,
       f'other={other_msg!r}')


class _FakeProc:
    """Enough of a Popen for `_spawn_detached`, which only starts it and returns."""
    pid = 424242

    def wait(self, timeout=None):
        return 0


def _restore_gate_checks(mod, ok):  # noqa: PLR0915 — one group: every way the rule refuses and falls open
    """What the enforcement must do, and every way it must FALL OPEN.

    The dangerous failure here is not a missed refusal — it is a refusal a routine cannot get
    past, which would block every release on this box. So the open paths are pinned as hard as
    the closed one.
    """
    tree = SCHEDULER

    # `_tree_dirty` is read against the REAL tree once — it must answer a tuple, because a None
    # here would make the refusal fall open on every box forever. Everything after it drives a
    # CONTROLLED dirty set: the live tree is clean right after a commit and dirty mid-edit, and
    # a check whose verdict depends on which moment it ran in pins nothing. (That is exactly
    # how this check first failed: it asserted a refusal while the tree was clean, i.e. while
    # the red's diff was genuinely restored, which is the behaviour the gate is FOR.)
    ok('tree_dirty_reads_a_real_tree', mod._tree_dirty(tree) is not None,
       'git status is unreadable here, so the refusal would fall open everywhere')

    pinned = ('src/rsched/__init__.py', 'tests/test_thing.py')
    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        real_dirty = mod._tree_dirty
        mod._tree_dirty = lambda root: pinned
        try:
            # RED, and the paths it was given are still dirty → REFUSE.
            _red_result(evidence, '1000', tree, pinned)
            refusal = mod._restore_gate(evidence, tree)
            ok('an_unrestored_red_refuses_the_next_arming',
               bool(refusal) and refusal.get('verdict') == 'refused', repr(refusal))
            ok('the_refusal_names_the_red_and_the_paths',
               bool(refusal) and refusal.get('red_stamp') == '1000'
               and sorted(refusal.get('still_dirty') or []) == sorted(pinned), repr(refusal))
            ok('the_refusal_says_how_to_get_past_it',
               bool(refusal) and 'quality' in refusal.get('refused', ''), repr(refusal))
            ok('the_refusal_carries_what_was_red',
               bool(refusal) and refusal.get('red_failures') == ['tests/t.py::test_x'],
               repr(refusal))
            # PARTIAL restore is still a refusal: one of the two paths put back is not a restore.
            mod._tree_dirty = lambda root: ('tests/test_thing.py',)
            partial = mod._restore_gate(evidence, tree)
            ok('a_partial_restore_still_refuses',
               bool(partial) and partial.get('still_dirty') == ['tests/test_thing.py'],
               repr(partial))
        finally:
            mod._tree_dirty = real_dirty

    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        real_dirty = mod._tree_dirty
        mod._tree_dirty = lambda root: pinned
        try:
            # A red over ANOTHER tree must never refuse this one (the builder's worktrees gate
            # through the same evidence dir, so this is the common case, not an exotic one).
            _red_result(evidence, '1001', Path('/nonexistent/other-tree'), pinned)
            ok('a_red_over_another_tree_does_not_refuse_this_one',
               mod._restore_gate(evidence, tree) is None,
               'only a red over THIS root may refuse it')
        finally:
            mod._tree_dirty = real_dirty

    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        # GREEN last → allowed, however dirty the tree is.
        _red_result(evidence, '2000', tree, ('src/rsched/__init__.py',), verdict='green')
        ok('a_green_last_verdict_allows_arming', mod._restore_gate(evidence, tree) is None)

    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        # RED whose paths are GONE → allowed, and the clearance is RECORDED.
        _red_result(evidence, '3000', tree, ('does/not/exist/anywhere.py',))
        ok('a_red_whose_diff_is_gone_allows_arming',
           mod._restore_gate(evidence, tree) is None)
        ok('clearing_a_red_writes_the_marker',
           (evidence / '3000.restored.json').exists())
        # and the marker holds on a second call even if the tree goes dirty again
        _red_result(evidence, '3000', tree, (mod._tree_dirty(tree) or ('x',))[:1])
        ok('a_cleared_red_stays_cleared', mod._restore_gate(evidence, tree) is None,
           'the marker is the witness; re-dirtying the tree must not resurrect the old red')

    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        # A red that recorded NO diff (an older gate) → falls open rather than refusing blind.
        _red_result(evidence, '4000', tree, ())
        ok('a_red_with_no_recorded_diff_falls_open',
           mod._restore_gate(evidence, tree) is None)
        # A red recorded by a gate whose pytest NEVER RAN authorizes no restore: it examined no
        # tree. A result file on disk may carry that shape though the verdict is composed as
        # `timeout`, which is why the check lives on both sides.
        (evidence / '4002.result.json').write_text(json.dumps(
            dict(verdict='red', mode='release', root=str(tree),
                 dirty=['src/rsched/__init__.py'],
                 stages=[_stage('fast', exit_code=1, failed=[],
                                invocation_error='the gate lock was still held after 30s, so '
                                                 'pytest never ran (flock exit 1, empty log)')],
                 flaky=[], real_failures=[])))
        ok('a_red_whose_pytest_never_ran_owes_no_restore',
           mod._restore_gate(evidence, tree) is None,
           'a lock-held or bad-selection red examined nothing, so it cannot demand a restore')
        # No evidence at all → allowed.
        ok('no_prior_verdict_allows_arming',
           mod._restore_gate(Path(tmp) / 'empty-subdir-that-is-not-there', tree) is None)

    # F1003: an ATTACHED red (tests or quality) is a verdict on the candidate too — fixed forward
    # inside a candidate it is exactly the case the release-only guard let through — while a
    # green RELEASE closes the window on every red before it.
    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        real_dirty = mod._tree_dirty
        mod._tree_dirty = lambda root: pinned
        try:
            for mode, stamp in (('tests', '6000'), ('quality', '6100')):
                mod._record_attached(evidence, stamp, tree, _stage(mode, exit_code=1,
                                                                  failed=['x']))
                written = json.loads((evidence / f'{stamp}.result.json').read_text())
                ok(f'an_attached_{mode}_verdict_records_what_the_guard_keys_on',
                   (written.get('mode'), written.get('root'), written.get('verdict'),
                    sorted(written.get('dirty') or [])) == (mode, str(tree), 'red', sorted(pinned)),
                   repr(written))
                refusal = mod._restore_gate(evidence, tree)
                ok(f'an_unrestored_{mode}_red_refuses_the_next_release',
                   bool(refusal) and refusal.get('red_stamp') == stamp, repr(refusal))
                (evidence / f'{stamp}.result.json').unlink()
            mod._record_attached(evidence, '6200', tree, _stage('tests', exit_code=1, failed=['x']))
            _red_result(evidence, '6300', tree, pinned, verdict='green')
            ok('a_green_release_closes_the_window_on_earlier_reds',
               mod._restore_gate(evidence, tree) is None)
            mod._record_attached(evidence, '6400', tree, _stage('tests', exit_code=0, failed=[]))
            mod._record_attached(evidence, '6350', tree, _stage('tests', exit_code=1, failed=['x']))
            mod._record_attached(evidence, '6500', tree, _stage('tests', exit_code=1, failed=['x']),
                                 deliberate=True)
            ok('a_deliberate_red_first_proof_arms_nothing',
               (mod._restore_gate(evidence, tree) or {}).get('red_stamp') == '6350',
               'a --red-first red is expected; the newest UNdeliberate red is the one owed')
            ok('a_later_green_tests_run_does_not_clear_a_red',
               (mod._restore_gate(evidence, tree) or {}).get('red_stamp') == '6350',
               'only a witnessed restore or a green release clears a red; fixing forward does not')
        finally:
            mod._tree_dirty = real_dirty

    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        # git UNREADABLE must fall open, never refuse on a tree it cannot see.
        _red_result(evidence, '5000', tree, ('src/rsched/__init__.py',))
        real_dirty = mod._tree_dirty
        mod._tree_dirty = lambda root: None
        try:
            ok('an_unreadable_tree_falls_open',
               mod._restore_gate(evidence, tree) is None,
               'a check that cannot see the tree must not refuse on inference')
        finally:
            mod._tree_dirty = real_dirty

    # AND THE WIRING: release mode must actually consult it, with exit 1 (restore), while the
    # cheap modes are never refused by it. Proven through main(), not by reading the branch.
    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        real_dir, real_release, real_dirty = mod._evidence_dir, mod._run_release, mod._tree_dirty
        ran = []
        mod._evidence_dir = lambda: evidence
        mod._run_release = lambda *a, **k: ran.append('release') or 0
        mod._tree_dirty = lambda root: pinned
        try:
            _red_result(evidence, '6000', tree, pinned)
            code = _main(mod, [str(tree), 'release'])
            ok('release_mode_refuses_with_exit_1', code == 1, f'code={code}')
            ok('a_refused_release_never_starts_the_gate', ran == [], repr(ran))
            # THE WAY THROUGH, end to end: a cheap `quality` call over the restored tree
            # witnesses the restore, and the next arming is allowed. If this check fails, the
            # enforcement is a trap rather than a rule — a routine could never ship again.
            mod._tree_dirty = lambda root: ()
            mod._quality = lambda root, env, python: _stage('quality')
            qcode = _main(mod, [str(tree), 'quality', '--python', sys.executable])
            ok('a_quality_call_over_the_restored_tree_is_not_refused', qcode == 0, f'code={qcode}')
            ok('the_quality_call_witnessed_the_restore',
               (evidence / '6000.restored.json').exists())
            mod._tree_dirty = lambda root: pinned      # dirty again: the re-applied fix
            code2 = _main(mod, [str(tree), 'release'])
            ok('after_a_witnessed_restore_the_release_is_allowed',
               code2 == 0 and ran == ['release'], f'code={code2} ran={ran}')
        finally:
            mod._evidence_dir, mod._run_release = real_dir, real_release
            mod._tree_dirty = real_dirty


def _uitest_checks(mod, ok):
    """The BROWSER selection runs in the `uitest` container, everything else here: a browser
    stage in the engine container shares the daemon's memory cgroup, and the kernel takes the
    daemon. What can silently undo that is a selection that STOPS reaching the container, so
    each shape a browser selection takes is pinned — plus the two that must stay here: the
    fast suite, and attached mode.
    """
    plain = {}
    prefix = mod._uitest(plain, ['-m', 'ui', '--durations=15'])
    ok('uitest_browser_stage_goes_to_the_container',
       prefix[:2] == [sys.executable, mod.UITEST_SUBMIT] and prefix[-1] == '--', prefix)
    ok('uitest_the_progress_plugin_travels_with_the_job',
       str(mod.GATE_PROGRESS) in prefix and mod.GATE_PROGRESS.exists(), prefix)
    ok('uitest_everything_selection_goes_to_the_container', bool(mod._uitest(plain, ['-m', ''])))
    ok('uitest_serial_rerun_goes_to_the_container',
       bool(mod._uitest(plain, ['-n', '0', *mod.RERUN_MARKER['ui'], 'tests/ui/x.py::t'])))
    ok('uitest_fast_stage_stays_here', mod._uitest(plain, ['--durations=15']) == [])
    ok('uitest_attached_mode_stays_here',
       mod._uitest({'RSCHED_TEST_CDP': 'http://172.30.7.10:9222'}, ['-m', 'ui']) == [])
    ok('uitest_the_client_exists_where_the_gate_calls_it', Path(mod.UITEST_SUBMIT).is_file(),
       mod.UITEST_SUBMIT)

    # A FRESH module: earlier check groups replace `_pytest` with fakes and leave them in place.
    mod = _load()
    sent = []

    class _Done:
        pid, returncode = 999999, 0

        def wait(self, timeout=None):
            return 0

    real = mod.subprocess.Popen
    mod.subprocess.Popen = lambda cmd, **kw: (sent.append(list(cmd)) or _Done())
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mod._pytest(SCHEDULER, plain, Path(tmp), 's', 'ui', 60, ['-m', 'ui'], 'PY')
            mod._pytest(SCHEDULER, plain, Path(tmp), 's', 'fast', 60, [], 'PY')
    finally:
        mod.subprocess.Popen = real
    ui_cmd, fast_cmd = sent
    ok('uitest_the_lock_is_still_taken_here_around_the_job',
       ui_cmd[:4] == ['flock', '-w', str(mod._LOCK_WAIT_S), GATE_LOCK]
       and mod.UITEST_SUBMIT in ui_cmd
       and ui_cmd.index(mod.UITEST_SUBMIT) < ui_cmd.index('PY'), ui_cmd)
    ok('uitest_the_fast_stage_command_is_unchanged', mod.UITEST_SUBMIT not in fast_cmd, fast_cmd)


def _memory_watch_checks(ok):
    """Per-stage memory sampling (D226).

    Three things have to hold, and the third is the one that would hurt:

    1. a stage's row names its peak and what fraction of the ceiling that was, and lands in the
       NON-stamped `memory-peaks.jsonl` so `_prune_evidence` (which groups digit-stamped names)
       cannot delete the week of peaks the caps are to be set from;
    2. the `ui` row is marked `covers_stage_work: false` — the browsers run in the `uitest`
       container and this process cannot read a sibling container's cgroup, so a near-idle
       `ui` peak describes the gate client, not the browsers (R3117);
    3. NOTHING about sampling may ever reach the gate: instrumentation beside a test run may
       cost the sample, never the run (F815). So an unreadable cgroup and an unwritable
       evidence dir are both driven here.
    """
    mod = _load()
    # (1) a readable cgroup — faked, because the host's own numbers would make the check
    # environment-dependent and this is an offline check.
    reads = {'memory.current': 2048, 'memory.max': 8192, 'memory.peak': 4096}
    mod._cgroup_int = reads.get
    mod._cgroup_events = lambda: {'high': 0, 'max': 0, 'oom': 0, 'oom_kill': 0}
    mod._held_bytes = lambda: 1024
    watch = mod._MemoryWatch('fast').start()
    time.sleep(0.05)
    row = watch.finish(1.5)
    ok('memory_a_stage_row_names_its_peak_and_the_share_of_the_ceiling',
       row.get('peak_bytes') == 2048 and row.get('limit_bytes') == 8192
       and row.get('peak_pct_of_limit') == 25.0 and row.get('stage') == 'fast', row)
    ok('memory_a_row_carries_the_held_share_apart_from_the_cache_inclusive_peak',
       row.get('held_peak_bytes') == 1024 and row.get('held_pct_of_limit') == 12.5, row)
    ok('memory_a_fast_stage_row_covers_the_work_it_measured',
       row.get('covers_stage_work') is True and row.get('scope') == 'engine-container', row)

    ui_row = mod._MemoryWatch('ui').start().finish(2.0)
    ok('memory_a_ui_row_says_it_does_not_cover_the_browsers',
       ui_row.get('covers_stage_work') is False, ui_row)

    with tempfile.TemporaryDirectory() as tmp:
        ev = Path(tmp)
        mod._record_memory(ev, '12345', row)
        mod._record_memory(ev, '12346', ui_row)
        record = ev / mod.MEMORY_PEAKS
        rows = [json.loads(line) for line in record.read_text().splitlines() if line.strip()]
        ok('memory_the_record_accumulates_one_row_per_stage',
           len(rows) == 2 and rows[0]['stamp'] == '12345' and rows[1]['stage'] == 'ui', rows)
        ok('memory_every_row_is_timestamped', all(r.get('at') for r in rows), rows)
        # the retention check that matters: the record must OUTLIVE a prune
        for name in ('12345-fast.log', '12346-fast.log'):
            (ev / name).write_text('x')
        mod._prune_evidence(ev, keep=1)
        ok('memory_the_week_of_peaks_survives_evidence_pruning', record.exists()
           and len(record.read_text().splitlines()) == 2, sorted(p.name for p in ev.iterdir()))

    # (3) the two failure shapes, each of which must be silent
    broken = _load()
    broken.CGROUP = Path('/no/such/cgroup')
    quiet = broken._MemoryWatch('fast').start().finish(1.0)
    ok('memory_an_unreadable_cgroup_records_nothing_and_raises_nothing', quiet == {}, quiet)
    ok('memory_an_unreadable_memory_stat_is_none_never_zero', broken._held_bytes() is None)
    ok('memory_an_unreadable_cgroup_starts_no_thread',
       broken._MemoryWatch('fast').start()._thread is None)
    try:
        mod._record_memory(Path('/no/such/dir'), 's', row)
        wrote = 'no raise'
    except OSError as exc:                                   # the point is none
        wrote = f'RAISED {exc!r}'
    ok('memory_an_unwritable_evidence_dir_is_silent', wrote == 'no raise', wrote)

    # and the stage path still produces a verdict with the peak folded in
    fresh = _load()
    fresh._cgroup_int = reads.get
    fresh._cgroup_events = dict

    class _Done:
        pid, returncode = 999998, 0

        def wait(self, timeout=None):
            return 0

    real = fresh.subprocess.Popen
    fresh.subprocess.Popen = lambda cmd, **kw: _Done()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            verdict = fresh._pytest(SCHEDULER, {}, Path(tmp), 's', 'fast', 60, [], 'PY')
            ok('memory_the_stage_verdict_carries_the_peak',
               verdict.get('memory', {}).get('peak_bytes') == 2048, verdict.get('memory'))
            ok('memory_a_stage_without_a_kill_says_nothing_about_one',
               'oom_kill' not in verdict.get('memory', {}), verdict.get('memory'))
    finally:
        fresh.subprocess.Popen = real

    # An OOM kill must reach the VERDICT, not just the evidence file: a stage that lost
    # workers to the kernel reports `timeout` with `failed: []`, and a reader who has only the
    # verdict must be able to tell "the host ran out of memory" from "the candidate is
    # broken", because the two call for opposite actions.
    killed = _load()
    killed._cgroup_int = reads.get
    # The counters are cumulative for the cgroup's whole life, so the row reports the DELTA
    # across the stage: the stub must therefore MOVE between the opening sample and the
    # closing one. A stub returning one fixed dict proves nothing — it reads as a cgroup that
    # took its kills before the stage began, which is exactly the case that must NOT be
    # attributed to this stage.
    _counters = iter([{'oom': 38, 'oom_kill': 8, 'max': 13442},
                      {'oom': 40, 'oom_kill': 13, 'max': 455516}])
    killed._cgroup_events = lambda: next(_counters, {'oom': 40, 'oom_kill': 13, 'max': 455516})
    real = killed.subprocess.Popen
    killed.subprocess.Popen = lambda cmd, **kw: _Done()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            verdict = killed._pytest(SCHEDULER, {}, Path(tmp), 's', 'fast', 60, [], 'PY')
            ok('memory_an_oom_kill_reaches_the_stage_verdict',
               verdict.get('memory', {}).get('oom_kill') == 5, verdict.get('memory'))
            note = verdict.get('crash_note') or ''
            ok('memory_the_crash_note_says_the_kernel_killed_it',
               'OOM-killed' in note and '5' in note, note)
            ok('memory_the_oom_note_says_it_is_not_the_candidate',
               'not the candidate failing' in note, note)
    finally:
        killed.subprocess.Popen = real


def _gate_progress_checks(ok):
    """The progress plugin may NEVER fail the session it measures (R3093).

    `record()` runs inside pytest's `runtest` hooks, where any raise becomes `INTERNALERROR`
    and kills the whole session — exit 3, no recorded failure, and `candidate_gate` reads that
    as `timeout` ("nothing is known"). One test pointing `AUDIT_GATE_PROGRESS` at an
    unwritable path is enough to do it.

    So both FATAL SHAPES are pinned here, driven through the real `record()`: a destination
    that cannot be opened, and a field `json.dumps` cannot serialize. Each must return without
    raising, and the writable case must still actually write — a guard that swallowed
    everything including success would make the whole ledger silently empty.
    """
    spec = importlib.util.spec_from_file_location(
        'gate_progress_under_test', GATE / 'gate_progress.py')
    gp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gp)
    before = os.environ.get('AUDIT_GATE_PROGRESS')
    try:
        os.environ['AUDIT_GATE_PROGRESS'] = '/x/does/not/exist/progress.jsonl'
        try:
            gp.record('report', nodeid='t::a', phase='call', outcome='passed')
            ok('gate_progress_unwritable_destination_does_not_raise', True)
        except Exception as exc:
            ok('gate_progress_unwritable_destination_does_not_raise', False, repr(exc))

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'progress.jsonl'
            os.environ['AUDIT_GATE_PROGRESS'] = str(dest)
            try:
                gp.record('report', nodeid='t::b', blob=object())
                ok('gate_progress_unserializable_field_does_not_raise', True)
            except Exception as exc:
                ok('gate_progress_unserializable_field_does_not_raise', False, repr(exc))
            gp.record('report', nodeid='t::c', phase='call', outcome='passed')
            rows = [json.loads(l) for l in dest.read_text().splitlines() if l.strip()]
            ok('gate_progress_still_records_when_it_can',
               [r['nodeid'] for r in rows] == ['t::c'],
               f'the guard must not swallow the WRITABLE case too: {rows}')
    finally:
        if before is None:
            os.environ.pop('AUDIT_GATE_PROGRESS', None)
        else:
            os.environ['AUDIT_GATE_PROGRESS'] = before


def _status_blocked_checks(mod, ok):
    """R3167: `status` names the stage the gate is IN, never the one it last completed, so a
    gate BLOCKED on the box-wide lock does not read as "still running the fast stage".

    The state reproduced here: `fast` finished (its progress file has its finishes), `ui` has
    STARTED — its log exists — and the log is still EMPTY, which is what `flock` waiting
    looks like. The stage named must be the one the gate is IN, and the
    reader must be told the stage has produced nothing yet, with the lock as the reason.
    """
    with tempfile.TemporaryDirectory() as tmp:
        ev = Path(tmp)
        stamp = '1793633215654564322-release'
        fast = ev / f'{stamp}-fast.progress.jsonl'
        fast.write_text(''.join(
            json.dumps({'event': 'finish', 'nodeid': f'tests/test_x.py::t{i}'}) + '\n'
            for i in range(3)), encoding='utf-8')
        (ev / f'{stamp}-fast.log').write_text('3 passed\n', encoding='utf-8')
        # the ui stage's log exists and is EMPTY: pytest has not written a byte, because
        # flock has not let it start
        later = time.time() + 2
        ui_log = ev / f'{stamp}-ui.log'
        ui_log.write_text('', encoding='utf-8')
        os.utime(ui_log, (later, later))

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = mod._status(ev, stamp)
        payload = json.loads(out.getvalue())

        ok('r3167_status_exits_unfinished_while_blocked', code == 2, f'exit={code}')
        ok('r3167_status_names_the_stage_it_is_in', payload.get('stage') == 'ui',
           f"reported stage={payload.get('stage')!r} — the stage with the newest LOG is `ui`; "
           'naming the last COMPLETED stage is what made a blocked gate read as a running one')
        ok('r3167_status_says_the_stage_has_produced_nothing',
           'lock' in str(payload.get('blocked', '')).lower(),
           f"blocked={payload.get('blocked')!r} — an empty log on the current stage means "
           'pytest never started (flock), and the reader must be told that, not a count '
           'belonging to the stage before it')


class _FakeProcess:
    """A process that exits after `exits_after` seconds of its own, with pid -1 so a kill is
    never attempted on a real one. `die()` is what a delivered signal does to it: it exits now,
    so a check of the kill path does not sit out the rest of a wedge nobody is waiting for."""

    def __init__(self, exits_after, code=0):
        self.pid = -1
        self._at = time.monotonic() + exits_after
        self._code = code

    def die(self):
        self._at = time.monotonic()

    def wait(self, timeout=None):
        left = self._at - time.monotonic()
        if timeout is not None and timeout < left:
            time.sleep(max(0, timeout))
            raise subprocess.TimeoutExpired('fake', timeout)
        time.sleep(max(0, left))
        return self._code


def _deadline_starts_at_the_tests_checks(mod, ok):
    """R3606: a stage's deadline starts when its tests begin, not when the process starts. A
    stage that spends its first minutes in the memory wait and is then cut off by the ceiling
    is neither a pass nor a failure — exit 124, `failed: []`, nodes unresolved.
    """
    # --- the prelude's arithmetic: it comes out of SPARE budget and nothing else -------------
    ok('prelude_is_spare_budget_only',
       mod._prelude(mod.STAGE_CEILING_S + 600, mod.STAGE_CEILING_S) == 600,
       f'got {mod._prelude(mod.STAGE_CEILING_S + 600, mod.STAGE_CEILING_S)}')
    ok('prelude_is_zero_without_spare',
       mod._prelude(mod.STAGE_CEILING_S, mod.STAGE_CEILING_S) == 0,
       'an attached gate with no spare must behave exactly as before this change')
    ok('prelude_is_never_negative',
       mod._prelude(60, mod.STAGE_CEILING_S) == 0, 'a nearly-spent gate grants none')
    ok('prelude_is_capped_at_the_memory_wait',
       mod._prelude(mod.STAGE_CEILING_S + 9999, mod.STAGE_CEILING_S) == mod.MEM_WAIT_CEILING_S,
       'past the wait that is its largest term, a non-testing session is a report, not a fund')
    ok('a_detached_release_has_spare_for_a_prelude',
       mod._prelude(mod.DETACHED_DEADLINE, mod.STAGE_CEILING_S) > 0,
       f'{mod.DETACHED_DEADLINE} - {mod.STAGE_CEILING_S}')

    with tempfile.TemporaryDirectory() as tmp:
        progress = Path(tmp) / 'p.jsonl'

        # --- the ledger reader ---------------------------------------------------------------
        ok('no_ledger_means_no_test_started', mod._first_test_at(progress) is None)
        progress.write_text(json.dumps({'event': 'session_start', 'time': 1000.0}) + '\n')
        ok('a_session_row_is_not_a_test_start', mod._first_test_at(progress) is None,
           'a session may sit in the flock wait, in collection, or in the memory wait')
        progress.write_text(json.dumps({'event': 'session_start', 'time': 1000.0}) + '\n'
                            + '{half written\n'
                            + json.dumps({'event': 'start', 'time': 1234.5,
                                          'nodeid': 'tests/x.py::t'}) + '\n'
                            + json.dumps({'event': 'start', 'time': 1300.0}) + '\n')
        ok('the_first_start_row_is_the_clock', mod._first_test_at(progress) == 1234.5,
           f'got {mod._first_test_at(progress)} — and a half-written row must not raise')

        # --- THE BEHAVIOUR: a long prelude does not consume the testing deadline -------------
        slow = Path(tmp) / 'slow.jsonl'

        def write_start_after(path, delay):
            def later():
                time.sleep(delay)
                path.write_text(json.dumps({'event': 'start', 'time': time.time(),
                                            'nodeid': 'tests/x.py::t'}) + '\n')
            thread = threading.Thread(target=later, daemon=True)
            thread.start()
            return thread

        # The poll interval must be shorter than the scenario, or the watcher never looks and
        # the check passes for the wrong reason — which is exactly what the first version of
        # this check did (`began=None` beside a green verdict, caught by asserting BOTH).
        real_poll = mod._TEST_START_POLL_S
        mod._TEST_START_POLL_S = 0.05
        try:
            write_start_after(slow, 0.6)
            # Tests begin at 0.6 s, so the stage's 1 s of testing runs to 1.6 s and a process
            # exiting at 1.3 s comes back green. Under the old arithmetic — one clock from
            # process start — 1 s expired at 1.0 s and killed it: exit 124, `failed: []`.
            code, timed_out, began = mod._await_tests(_FakeProcess(1.3), slow, 1, 2)
            ok('a_slow_prelude_does_not_eat_the_testing_clock',
               code == 0 and not timed_out,
               f'code={code} timed_out={timed_out} — the stage exited after its prelude plus '
               'most of its deadline and must not be killed')
            ok('the_prelude_is_measured_not_assumed', began is not None,
               f'began={began} — None means the watcher never saw the first test, so the '
               'verdict above says nothing about the clock')
        finally:
            mod._TEST_START_POLL_S = real_poll

        # --- a stage that finishes inside ONE poll interval is still measured ----------------
        # Measured on the live gate: a 1.2 s `tests` call reported `began=None` with six tests
        # passed, because the watcher never got to look while it ran. `None` must mean "no test
        # ever started", so the ledger is read once more after the session ends.
        quick = Path(tmp) / 'quick.jsonl'

        def write_now():
            time.sleep(0.05)
            quick.write_text(json.dumps({'event': 'start', 'time': time.time(),
                                         'nodeid': 'tests/x.py::t'}) + '\n')
        threading.Thread(target=write_now, daemon=True).start()
        _code, _to, began = mod._await_tests(_FakeProcess(0.2), quick, 30, 0)
        ok('a_stage_finishing_inside_one_poll_is_still_measured', began is not None,
           f'began={began} — None would falsely read as "no test ever started"')

        # --- what must NOT change: a session that never starts a test is still killed --------
        # The fake has pid -1 so a real process group can never be signalled; the kill is
        # RECORDED instead, and restored at once — a double that reached os.killpg for real
        # would be a selftest able to kill the box it runs on.
        killed, wedged = [], []
        real_killpg = mod.os.killpg
        mod.os.killpg = lambda pid, sig: (killed.append((pid, sig)), wedged[-1].die())
        try:
            never = Path(tmp) / 'never.jsonl'
            wedged.append(_FakeProcess(30))
            code, timed_out, began = mod._await_tests(wedged[-1], never, 1, 0)
            ok('a_session_that_never_tests_is_still_killed', code == 124 and timed_out,
               f'code={code} timed_out={timed_out} — R3428: a wedged stage held the gate lock '
               'for 80 minutes; the deadline exists for exactly that')
            ok('no_test_start_is_reported_as_none', began is None,
               'the loudest reading: the stage produced no test at all')
            ok('the_wedged_stage_was_signalled', killed and killed[0][1] == signal.SIGTERM,
               repr(killed))

            # --- a wedge AFTER the tests begin is still killed on the testing clock ----------
            late = Path(tmp) / 'late.jsonl'
            late.write_text(json.dumps({'event': 'start', 'time': time.time(),
                                        'nodeid': 'tests/x.py::t'}) + '\n')
            wedged.append(_FakeProcess(30))
            code, timed_out, _b = mod._await_tests(wedged[-1], late, 1, 600)
            ok('a_wedge_after_the_tests_begin_is_killed_on_the_testing_clock',
               code == 124 and timed_out,
               f'code={code} — once testing has begun the prelude allowance is spent and gone')
        finally:
            mod.os.killpg = real_killpg

    # --- R3599: the row says WHAT RAN, so a selection can be priced from history ------------
    whole = mod.selection_key(['--durations=15'])
    ok('a_whole_suite_call_keys_as_whole_suite', whole['selection'] == 'whole-suite',
       repr(whole))
    two = mod.selection_key(['-n', '0', 'tests/test_a.py', 'tests/test_b.py'])
    ok('a_two_file_call_keys_differently', two['selection'] != whole['selection'], repr(two))
    ok('the_key_carries_the_worker_count', two['selection_workers'] == '0',
       'the same paths at 4 xdist workers hold ~2.4 GB more than at none — R3599')
    ok('a_default_worker_count_is_named_not_blank',
       whole['selection_workers'] == 'auto', repr(whole))
    ok('the_browser_marker_is_part_of_the_key',
       mod.selection_key(['-m', 'ui'])['selection_marks'] == 'ui',
       repr(mod.selection_key(['-m', 'ui'])))
    ok('the_same_selection_keys_the_same',
       mod.selection_key(['tests/test_b.py', 'tests/test_a.py'])['selection']
       == mod.selection_key(['tests/test_a.py', 'tests/test_b.py'])['selection'],
       'order must not split one selection into two histories')
    ok('the_key_is_short_enough_for_a_row', len(two['selection']) <= 16,
       f"{two['selection']} — a whole-suite call's paths would otherwise be a 4,000-char field")

    # --- every stage is granted one, through the real dispatch -------------------------------
    _verdict, calls, _s, _f, _r = _drive(
        mod, 'fast', mod.DETACHED_DEADLINE,
        {'fast': _stage('fast'), 'ui': _stage('ui')})
    by = {c['label']: c for c in calls}
    ok('the_fast_stage_is_granted_a_prelude', (by.get('fast') or {}).get('prelude', 0) > 0,
       repr(by.get('fast')))
    ok('the_ui_stage_is_granted_a_prelude', (by.get('ui') or {}).get('prelude', 0) > 0,
       repr(by.get('ui')))
    ok('the_testing_deadline_is_still_the_stage_ceiling',
       (by.get('fast') or {}).get('deadline') == mod.STAGE_CEILING_S,
       f"deadline={(by.get('fast') or {}).get('deadline')} — the prelude is granted BESIDE it, "
       'never carved out of it')


def _dispatch_checks(mod, ledgers, ok):  # noqa: PLR0915 — one group: the stage loop's whole verdict ladder
    """The stage loop's own decisions: which stage re-runs, with which selection, to which
    verdict — plus the call shapes `main()` refuses and the `status` poll's contract."""
    # 1 — the marker table itself: fast and ui are re-runnable, quality is NOT.
    ok('fast_is_rerunnable', 'fast' in mod.RERUN_MARKER, repr(sorted(mod.RERUN_MARKER)))
    ok('ui_is_rerunnable', 'ui' in mod.RERUN_MARKER, repr(sorted(mod.RERUN_MARKER)))
    ok('quality_is_not_rerunnable', 'quality' not in mod.RERUN_MARKER,
       'a lint failure is deterministic — re-running it could only launder a real red')
    ok('fast_marker_is_the_default_selection', mod.RERUN_MARKER.get('fast') == (),
       repr(mod.RERUN_MARKER.get('fast')))
    ok('ui_marker_is_the_browser_marker', tuple(mod.RERUN_MARKER.get('ui')) == ('-m', 'ui'),
       repr(mod.RERUN_MARKER.get('ui')))

    # 2 — THE D173 BEHAVIOUR: a fast-stage failure that passes serially is `flaky`, not `red`.
    node = 'tests/test_thing.py::test_flaky'
    verdict, calls, _s, flaky, real = _drive(
        mod, 'fast', 4000,
        {'fast': _stage('fast', exit_code=1, failed=[node]),
         'fast-serial': _stage('fast-serial', exit_code=0, failed=[]),
         'ui': _stage('ui')})
    ok('fast_flake_is_flaky_not_red', verdict == 'flaky', f'verdict={verdict}')
    ok('fast_flake_names_the_node', flaky == [node] and real == [], f'flaky={flaky} real={real}')
    ok('fast_rerun_actually_ran', [c['label'] for c in calls][:2] == ['fast', 'fast-serial'],
       repr([c['label'] for c in calls]))

    # 2b — R2895: a CLEARED fast flake must still reach the BROWSER stage. A `flaky` decided
    #      inside the stage loop would skip `ui` entirely and release on a verdict whose
    #      console suite never ran.
    ok('cleared_fast_flake_still_runs_the_browser_stage',
       [c['label'] for c in calls] == ['fast', 'fast-serial', 'ui'],
       'a cleared flake skipped the browser suite: ' + repr([c['label'] for c in calls]))

    # 2c — and a flake cleared in `fast` must not hide a REAL failure found later in `ui`.
    uireal = 'tests/ui/test_console.py::test_banner@browser'
    verdict, calls, _s, flaky, real = _drive(
        mod, 'fast', 4000,
        {'fast': _stage('fast', exit_code=1, failed=[node]),
         'fast-serial': _stage('fast-serial', exit_code=0, failed=[]),
         'ui': _stage('ui', exit_code=1, failed=[uireal]),
         'ui-serial': _stage('ui-serial', exit_code=1,
                             failed=['tests/ui/test_console.py::test_banner'])})
    ok('a_real_ui_failure_after_a_fast_flake_is_red', verdict == 'red', f'verdict={verdict}')
    ok('the_fast_flake_is_still_named_beside_the_real_ui_failure',
       flaky == [node] and real == [uireal], f'flaky={flaky} real={real}')

    # 2d — two stages, two flakes: both are carried, and the verdict is still releasable.
    verdict, calls, _s, flaky, real = _drive(
        mod, 'fast', 4000,
        {'fast': _stage('fast', exit_code=1, failed=[node]),
         'fast-serial': _stage('fast-serial', exit_code=0, failed=[]),
         'ui': _stage('ui', exit_code=1, failed=[uireal]),
         'ui-serial': _stage('ui-serial', exit_code=0, failed=[])})
    ok('flakes_from_both_stages_are_accumulated',
       verdict == 'flaky' and flaky == [node, uireal] and real == [],
       f'verdict={verdict} flaky={flaky} real={real}')
    serial = next((c for c in calls if c['label'] == 'fast-serial'), {'extra': []})
    ok('fast_rerun_is_serial', serial['extra'][:2] == ['-n', '0'], repr(serial['extra']))
    ok('fast_rerun_does_not_borrow_the_ui_marker', '-m' not in serial['extra'],
       'the fast stage must re-run its OWN selection: ' + repr(serial['extra']))
    ok('fast_rerun_reselects_the_failed_node', node in serial['extra'], repr(serial['extra']))

    # 3 — a fast failure that REPRODUCES serially stays red. The re-run may only downgrade a
    #     failure it cleared; this is the property that keeps the change from laundering reds.
    verdict, _c, _s, flaky, real = _drive(
        mod, 'fast', 4000,
        {'fast': _stage('fast', exit_code=1, failed=[node]),
         'fast-serial': _stage('fast-serial', exit_code=1, failed=[node])})
    ok('reproducible_fast_failure_stays_red', verdict == 'red' and real == [node],
       f'verdict={verdict} real={real}')

    # 4 — an invocation error in the fast re-run keeps the parallel reds REAL (F565, unchanged),
    #     and it is still a `red` that LEAVES the loop: nothing is known about those nodes, so
    #     the browser stage would be gating a tree that is going to be restored.
    verdict, _c, _s, flaky, real = _drive(
        mod, 'fast', 4000,
        {'fast': _stage('fast', exit_code=1, failed=[node]),
         'fast-serial': _stage('fast-serial', exit_code=4, failed=[], invocation_error=True)})
    ok('fast_rerun_invocation_error_is_red', verdict == 'red' and real == [node],
       f'verdict={verdict} real={real}')

    # 5 — quality still has NO re-run: a lint red returns red and calls no serial suite.
    verdict, calls, _s, _f, _r = _drive(
        mod, 'quality', 4000, {}, quality_result=_stage('quality', exit_code=1, failed=['ruff']))
    ok('quality_red_is_red', verdict == 'red', f'verdict={verdict}')
    ok('quality_never_reruns', calls == [], repr(calls))

    # 6 — the browser stage keeps exactly the behaviour it had.
    uinode = 'tests/ui/test_x.py::test_y@browser'
    verdict, calls, _s, flaky, real = _drive(
        mod, 'ui', 4000,
        {'ui': _stage('ui', exit_code=1, failed=[uinode]),
         'ui-serial': _stage('ui-serial', exit_code=0, failed=[])})
    ok('ui_flake_still_flaky', verdict == 'flaky' and flaky == [uinode],
       f'verdict={verdict} flaky={flaky}')
    userial = next((c for c in calls if c['label'] == 'ui-serial'), {'extra': []})
    ok('ui_rerun_keeps_its_marker', userial['extra'][:4] == ['-n', '0', '-m', 'ui'],
       repr(userial['extra']))
    ok('ui_rerun_strips_the_parametrize_suffix',
       'tests/ui/test_x.py::test_y' in userial['extra'] and uinode not in userial['extra'],
       repr(userial['extra']))

    # 7 — a green run is still green and re-runs nothing.
    verdict, calls, _s, _f, _r = _drive(
        mod, 'fast', 4000, {'fast': _stage('fast'), 'ui': _stage('ui')})
    ok('green_reruns_nothing', verdict == 'green' and len(calls) == 2,
       f'verdict={verdict} calls={[c["label"] for c in calls]}')

    # 8 — F651: `--detach` is honoured in tests mode and REFUSED where it cannot work.
    # A `tests --detach` that ran ATTACHED would record no spawn and die at the action's cap.
    spawned = []
    # Saved and restored at the end of this block: a stub left installed here would leak into
    # every later check, and the detached-child check (which calls the REAL function) would
    # measure the stub instead. A leaked double cannot fail loudly, it can only make a later
    # check meaningless, so the restore is part of the check.
    _real_spawn_detached = mod._spawn_detached
    mod._spawn_detached = lambda *a, **k: (spawned.append(dict(args=a, kw=k)) or 'STAMP')
    code = _main(mod, [str(SCHEDULER), 'tests', '--detach', '-q'])
    ok('tests_detach_spawns', len(spawned) == 1, f'spawned={len(spawned)} code={code}')
    ok('tests_detach_returns_unfinished', code == 2, f'code={code}')
    ok('tests_detach_passes_its_mode',
       spawned and spawned[-1]['kw'].get('mode') == 'tests', repr(spawned[-1:]))
    ok('tests_detach_forwards_pytest_args',
       spawned and list(spawned[-1]['kw'].get('args') or []) == ['-q'], repr(spawned[-1:]))
    spawned.clear()
    code = _main(mod, [str(SCHEDULER), 'quality', '--detach'])
    ok('quality_detach_is_refused_not_ignored', code == 3 and not spawned,
       f'code={code} spawned={len(spawned)}')
    ok('detachable_is_release_and_tests', tuple(mod.DETACHABLE) == ('release', 'tests'),
       repr(mod.DETACHABLE))
    mod._spawn_detached = _real_spawn_detached

    # 9 — F651: a detached tests gate is polled by the SAME status contract, so its result
    # file must carry `verdict`. The mapping has no `flaky`: only the release gate's own
    # serial re-run may call a failure flaky.
    ok('tests_verdict_green', mod._tests_verdict(_stage('tests')) == 'green')
    ok('tests_verdict_red', mod._tests_verdict(_stage('tests', exit_code=1,
                                                      failed=['x'])) == 'red')
    ok('tests_verdict_timeout_not_red',
       mod._tests_verdict(_stage('tests', exit_code=1, timed_out=True)) == 'timeout')
    ok('tests_verdict_unfinished_is_timeout',
       mod._tests_verdict(_stage('tests', exit_code=1, unfinished=['a'])) == 'timeout')

    # 11 — F693 / R2574: a crashed xdist worker whose node PASSED on another worker is `flaky`
    #      (releasable), not a `red` with three empty lists — `failed: []`, `flaky: []` and one
    #      `[worker, node]` pair in `unfinished`. These checks drive those row shapes.
    crash_node = 'tests/ui/routine/test_routine_page.py::test_archiving@browser'
    serial_no = itertools.count()

    def _ledger(rows):
        path = ledgers / f'ledger-{next(serial_no)}.jsonl'
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return path

    # The exact row sequence the three real gates wrote: gw0 starts and never finishes (its
    # process died), gw11 then runs the same node to a PASS in the same session.
    folded = mod._progress(_ledger([
        dict(event='start', worker='gw0', nodeid=crash_node),
        dict(event='browser_diagnostic_failed', worker='gw0', nodeid=crash_node),
        dict(event='start', worker='gw11', nodeid=crash_node),
        dict(event='report', worker='gw11', nodeid=crash_node, phase='setup', outcome='passed'),
        dict(event='report', worker='gw11', nodeid=crash_node, phase='call', outcome='passed'),
        dict(event='report', worker='gw11', nodeid=crash_node, phase='teardown',
             outcome='passed'),
        dict(event='finish', worker='gw11', nodeid=crash_node)]))
    ok('crash_is_not_unfinished', folded['unfinished'] == [], repr(folded['unfinished']))
    ok('crash_is_collected_with_its_worker', folded['crashed'] == [['gw0', crash_node]],
       repr(folded['crashed']))
    ok('crash_reports_no_failure', folded['failed'] == [], repr(folded['failed']))
    ok('crash_note_says_worker_crashed_and_names_the_node',
       'worker crashed' in folded.get('note', '') and crash_node in folded.get('note', '')
       and 'gw0' in folded['note'] and 'gw11' in folded['note'], repr(folded.get('note')))

    # A node that reached NO verdict anywhere stays unfinished — nothing is known about it, so
    # it must never be laundered into a releasable verdict by the crash path.
    lonely = mod._progress(_ledger([dict(event='start', worker='gw3', nodeid=crash_node)]))
    ok('unresolved_node_stays_unfinished', lonely['unfinished'] == [['gw3', crash_node]]
       and lonely['crashed'] == [] and 'note' not in lonely, repr(lonely))

    # A pass by the SAME worker is an ordinary completion, not a crash (defensive: the `finish`
    # row is what normally clears it, but a lost `finish` must not fabricate a crash).
    same = mod._progress(_ledger([
        dict(event='start', worker='gw3', nodeid=crash_node),
        dict(event='report', worker='gw3', nodeid=crash_node, phase='call', outcome='passed')]))
    ok('same_worker_pass_is_not_a_crash', same['crashed'] == [], repr(same))

    # The verdict ladder: crash-only → flaky, releasable, naming the node.
    verdict, calls, _s, flaky, real = _drive(
        mod, 'ui', 4000,
        {'ui': _stage('ui', exit_code=1, failed=[], unfinished=[],
                      crashed=[['gw0', crash_node]], crash_note='worker crashed: gw0 …')})
    ok('crash_only_stage_is_flaky_not_red', verdict == 'flaky', f'verdict={verdict}')
    ok('crash_only_names_the_node', flaky == [crash_node] and real == [],
       f'flaky={flaky} real={real}')
    ok('crash_only_runs_no_serial_rerun', [c['label'] for c in calls] == ['ui'],
       'a crashed worker needs no second opinion — the ledger already holds a PASS: '
       + repr([c['label'] for c in calls]))

    # A crash BESIDE a real reported failure is still red: the guard is strict.
    verdict, _c, _s, _f, real = _drive(
        mod, 'ui', 4000,
        {'ui': _stage('ui', exit_code=1, failed=['tests/ui/test_x.py::test_real@browser'],
                      crashed=[['gw0', crash_node]]),
         'ui-serial': _stage('ui-serial', exit_code=1,
                             failed=['tests/ui/test_x.py::test_real'])})
    ok('crash_beside_a_real_failure_is_red', verdict == 'red' and real, f'verdict={verdict}')

    # A crash beside an UNRESOLVED node is a timeout, never releasable.
    verdict, _c, _s, _f, _r = _drive(
        mod, 'ui', 4000,
        {'ui': _stage('ui', exit_code=1, failed=[], unfinished=[['gw5', 'tests/ui/t.py::x']],
                      crashed=[['gw0', crash_node]])})
    ok('crash_beside_an_unresolved_node_is_timeout', verdict == 'timeout', f'verdict={verdict}')

    # R2574 point 3: exit non-zero, nothing reported failed, a node unresolved → `timeout`
    # (re-run the stage), NOT a red that makes the caller restore a sound candidate.
    verdict, _c, _s, _f, _r = _drive(
        mod, 'ui', 4000,
        {'ui': _stage('ui', exit_code=1, failed=[],
                      unfinished=[['gw5', 'tests/ui/t.py::x']])})
    ok('unresolved_only_stage_is_timeout_not_red', verdict == 'timeout', f'verdict={verdict}')

    # pytest never RAN — the shared lock was still held at the ceiling (flock exit 1, empty
    # log), which `_not_a_red` detects. Composed as a red (no failures, no unfinished nodes),
    # the verdict would make the re-arm guard demand the restore of changes no check looked
    # at. Same class as the crash and unresolved branches above.
    verdict, _c, _s, _f, _r = _drive(
        mod, 'fast', 4000,
        {'fast': _stage('fast', exit_code=1, failed=[],
                        invocation_error='the gate lock was still held after 30s, so pytest '
                                         'never ran (flock exit 1, empty log)')})
    ok('a_lock_held_stage_is_timeout_not_red', verdict == 'timeout', f'verdict={verdict}')
    # A bad path or an empty selection is the same statement about the candidate: nothing.
    verdict, _c, _s, _f, _r = _drive(
        mod, 'fast', 4000,
        {'fast': _stage('fast', exit_code=4, failed=[],
                        invocation_error='pytest usage error (exit 4)')})
    ok('an_invocation_error_stage_is_timeout_not_red', verdict == 'timeout', f'verdict={verdict}')
    # ...and a stage that really failed is STILL red when it carries no invocation error: the
    # new branch must not swallow a reproducing failure on its way past.
    verdict, _c, _s, _f, real = _drive(
        mod, 'fast', 4000,
        {'fast': _stage('fast', exit_code=1, failed=['tests/t.py::a']),
         'fast-serial': _stage('fast-serial', exit_code=1, failed=['tests/t.py::a'])})
    ok('a_real_failure_is_still_red_after_the_invocation_check',
       verdict == 'red' and real == ['tests/t.py::a'], f'verdict={verdict} real={real}')

    # tests mode gets the same classification: it runs under `-n auto` too, and it is the mode
    # this routine commits behind.
    ok('tests_verdict_crash_is_flaky',
       mod._tests_verdict(_stage('tests', exit_code=1, crashed=[['gw0', crash_node]]))
       == 'flaky')
    ok('tests_verdict_crash_with_real_failure_is_red',
       mod._tests_verdict(_stage('tests', exit_code=1, failed=['x'],
                                 crashed=[['gw0', crash_node]])) == 'red')

    # 12 — REPLAY against whatever REAL browser-stage ledgers the evidence dir still holds:
    #      `_progress` must parse each one, and `_crash_only` must agree with what it parsed.
    #      Deliberately NOT asserting that a crash is present, and pinning no stamp era: the
    #      evidence dir rotates, and a selftest that reds on its own age hides the next real
    #      red. A pruned dir SKIPS instead.
    real_ledgers = sorted(mod.DEFAULT_EVIDENCE.glob('*-ui.progress.jsonl'))
    replayed = [(p.name, mod._progress(p)) for p in real_ledgers]
    if replayed:
        agrees = all(mod._crash_only(_stage('ui', exit_code=1, **{
            k: f[k] for k in ('failed', 'unfinished', 'crashed')}))
            == bool(f['crashed'] and not f['failed'] and not f['unfinished'])
            for _n, f in replayed)
        ok('real_gate_ledgers_replay_consistently', agrees,
           repr([(n, len(f['crashed']), len(f['failed']), len(f['unfinished']))
                 for n, f in replayed]))
    else:
        ok('real_gate_ledgers_replay_consistently', True,
           'evidence dir pruned — the synthetic checks above still pin the behaviour')

    # 13 — R2663: `status --wait` is a BLOCKING poll. What must hold: the bare poll is
    #      unchanged (scheduler-builder's 25-polls-per-run loop must keep working byte for
    #      byte), a verdict already written is read at once however long the wait allowed, and
    #      a wait that ELAPSES reports `running` and exits 2 — never green, never red.
    with tempfile.TemporaryDirectory() as tmp:
        evidence = Path(tmp)
        started = time.monotonic()
        code = mod._status(evidence, 'missing-stamp')
        ok('bare_poll_does_not_block',
           code == 2 and time.monotonic() - started < 1.0,
           f'code={code} elapsed={time.monotonic() - started:.2f}s')

        mod._WAIT_POLL_S = 0.05   # the real 15s cadence would make these checks a wall clock
        started = time.monotonic()
        code = mod._status(evidence, 'missing-stamp', wait=1)
        elapsed = time.monotonic() - started
        ok('elapsed_wait_is_unfinished_not_green',
           code == 2 and 0.9 < elapsed < 4.0, f'code={code} elapsed={elapsed:.2f}s')

        (evidence / 'done.result.json').write_text(json.dumps(
            dict(verdict='green', stamp='done', stages=[])))
        started = time.monotonic()
        code = mod._status(evidence, 'done', wait=600)
        elapsed = time.monotonic() - started
        ok('wait_returns_at_once_when_the_verdict_is_there',
           code == 0 and elapsed < 1.0, f'code={code} elapsed={elapsed:.2f}s')

        (evidence / 'bad.result.json').write_text(json.dumps(
            dict(verdict='red', stamp='bad', stages=[])))
        ok('wait_preserves_the_restore_code',
           mod._status(evidence, 'bad', wait=600) == 1)

    # F651's rule, applied to the new flag: a mode that cannot honour it REFUSES it.
    ok('wait_outside_status_exits_3',
       _main(mod, [str(SCHEDULER), 'quality', '--wait', '30']) == 3)
    ok('negative_wait_exits_3',
       _main(mod, [str(SCHEDULER), 'status', '--stamp', 'x', '--wait', '-5']) == 3)

    # 10 — F648: a bad CALL SHAPE must not land on 2, which `status` uses for "still running".
    ok('bad_mode_exits_3', _main(mod, [str(SCHEDULER), 'nonsense']) == 3)
    ok('status_without_stamp_exits_3', _main(mod, [str(SCHEDULER), 'status']) == 3)
    ok('unknown_flag_in_status_exits_3',
       _main(mod, [str(SCHEDULER), 'status', '--stamp', 'x', '--from', 'nope']) == 3)


def test_the_progress_plugin_never_fails_the_session_it_measures():
    _run(_gate_progress_checks)


def test_a_stage_records_its_memory_and_sampling_never_reaches_the_gate():
    _run(_memory_watch_checks)


def test_status_names_the_stage_a_blocked_gate_is_in():
    _run(_status_blocked_checks, _load())


def test_the_stage_deadline_starts_at_its_first_test():
    _run(_deadline_starts_at_the_tests_checks, _load())


def test_the_stage_loop_reruns_and_classifies_each_stage(tmp_path):
    _run(_dispatch_checks, _load(), tmp_path)


# F652: a terminated gate must reap its pytest children or they keep the gate lock.
def test_a_terminated_gate_takes_its_pytest_children_with_it():
    _run(_f652_checks, _load())


# THE RESTORE RULE, ENFORCED: the gate refuses to re-arm over a tree whose previous verdict was
# red unless a restore happened. These drive `_restore_gate` with controlled evidence, so they
# pin the DISPATCH — which trees are refused, which fall open, and when the marker is written —
# rather than the text of a condition.
def test_a_red_refuses_the_next_arming_until_its_restore_is_witnessed():
    _run(_restore_gate_checks, _load())


# R2995: the flock ceiling is a CALLER's choice, and it has to travel everywhere the lock is
# taken. A blocked gate gives not a wrong verdict but NO verdict — `invocation_error` at the
# ceiling with pytest never run, one turn per ceiling. Each check is one way the ceiling could
# fail to arrive, which is the only way the flag is silently useless.
def test_the_lock_wait_reaches_every_place_the_lock_is_taken():
    _run(_lock_wait_checks, _load())


# The browser stage's own container: which selections reach it, and that the lock, the plugin
# and the fast stage are exactly as they were.
def test_a_browser_selection_runs_in_the_uitest_container():
    _run(_uitest_checks, _load())


def _stamp_identity_checks(mod, ok):
    """A verdict must IDENTIFY what it judged: the head commit of the tree, and which copy of
    the gate script produced it — the merge step refuses a stamp that cannot say either, so a
    gate that stopped recording them would silently stop every merge. The unreadable cases
    fall to None (never a guess), the way `_tree_dirty` already falls open.
    """
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / 'repo'
        repo.mkdir()
        run = lambda *a: subprocess.run(['git', '-C', str(repo), *a], capture_output=True,  # noqa: E731
                                        text=True, check=True, timeout=60)
        run('init', '--quiet', '--initial-branch=main')
        run('config', 'user.email', 't@t')
        run('config', 'user.name', 't')
        (repo / 'f.txt').write_text('x')
        run('add', '-A')
        run('commit', '--quiet', '-m', 'one')
        head = run('rev-parse', 'HEAD').stdout.strip()
        ok('tree_commit_reads_the_head', mod._tree_commit(repo) == head,
           f'{mod._tree_commit(repo)!r} != {head!r}')
        ok('a_tree_git_cannot_read_answers_none_not_a_guess',
           mod._tree_commit(Path(tmp) / 'not-a-repo') is None)
        identity = mod._script_identity()
        ok('the_script_identity_names_the_copy_that_ran',
           identity.get('path', '').endswith('candidate_gate.py')
           and len(identity.get('sha256') or '') == 64, repr(identity))
        evidence = Path(tmp) / 'ev'
        evidence.mkdir()
        summary = mod._record_attached(evidence, '7000', repo,
                                       _stage('tests', exit_code=0))
        ok('an_attached_verdict_records_commit_and_gate_script',
           summary.get('commit') == head
           and summary.get('gate_script', {}).get('sha256') == identity['sha256'],
           repr({k: summary.get(k) for k in ('commit', 'gate_script')}))
        written = json.loads((evidence / '7000.result.json').read_text())
        ok('the_result_file_carries_both_fields',
           written.get('commit') == head and 'gate_script' in written, repr(written))
        ok('an_attached_verdict_names_the_stage_it_ran',
           written.get('stages_run') == [], repr(written.get('stages_run')))

        # UNKNOWN IS NOT CLEAN: a tree git cannot read records None, never an empty list, so a
        # merge reading it can refuse rather than clear a candidate on no evidence.
        unreadable = mod._identity(Path(tmp) / 'not-a-repo')
        ok('an_unreadable_tree_records_dirty_as_none',
           unreadable['dirty'] is None and unreadable['commit'] is None, repr(unreadable))

        # A TREE THAT MOVES UNDER THE GATE is not a tree the gate judged.
        before = mod._identity(repo)
        (repo / 'f.txt').write_text('changed while the gate ran')
        moved = mod._identity_moved(before, mod._identity(repo))
        ok('a_working_tree_change_under_the_gate_is_named',
           'changed under the gate' in moved, repr(moved))
        run('add', '-A')
        run('commit', '--quiet', '-m', 'two')
        committed = mod._identity_moved(before, mod._identity(repo))
        ok('a_commit_under_the_gate_is_named',
           'moved under the gate' in committed, repr(committed))
        ok('an_unmoved_tree_is_not_named',
           mod._identity_moved(before, before) == '', repr(mod._identity_moved(before, before)))


def _torn_ledger_checks(mod, ok):
    """A progress row cut off mid-write is by construction possible (the plugin appends with no
    transaction), and a reader that raises on one turns a diagnostic into a dead gate.
    """
    with tempfile.TemporaryDirectory() as tmp:
        ledger = Path(tmp) / 'p.jsonl'
        whole = json.dumps(dict(event='report', worker='gw0', nodeid='t.py::t',
                                outcome='failed', phase='call')) + '\n'
        torn = '{"event": "rep'
        ledger.write_text(whole + torn)
        folded = mod._progress(ledger)
        ok('a_torn_row_is_skipped_and_the_whole_rows_still_count',
           folded['failed'] == ['t.py::t'], repr(folded))


def test_a_verdict_identifies_the_commit_and_the_gate_that_judged_it():
    _run(_stamp_identity_checks, _load())


def test_a_progress_row_cut_off_mid_write_is_absent_evidence_never_a_crash():
    _run(_torn_ledger_checks, _load())


def test_the_evidence_fold_reads_a_release_back_from_the_gates_own_directory(tmp_path):
    """The fold runs as a script beside the gate and has no evidence default of its own, so with
    no `--evidence` it must find what a release left where the gate was told to write it."""
    evidence = tmp_path / 'gate-evidence'
    evidence.mkdir()
    (evidence / '1000-release.result.json').write_text(json.dumps(
        dict(verdict='green', flake_ratio=None, stages=[_stage('fast')])))
    (evidence / '1001-tests.result.json').write_text(json.dumps(
        dict(verdict='red', stages=[_stage('tests', exit_code=1)])))
    done = subprocess.run([sys.executable, str(GATE / 'gate_evidence_fold.py'), '--json'],
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    folded = json.loads(done.stdout)
    assert [(row['stamp'], row['verdict']) for row in folded['verdicts']] == [
        ('1000-release', 'green')]
    assert folded['window'] == 'release stamps only'


# ---- which bytes a verdict is about, through the gate's own modes ---------------------------

def _tree(tmp_path):
    """A throwaway repository the gate accepts as ROOT: a clean `main` holding `src/rsched`."""
    repo = tmp_path / 'tree'
    (repo / 'src' / 'rsched').mkdir(parents=True)
    (repo / 'src' / 'rsched' / '__init__.py').write_text('__version__ = "0.0.0"\n')
    for words in (('init', '--quiet', '--initial-branch=main'), ('config', 'user.email', 't@t'),
                  ('config', 'user.name', 't'), ('add', '-A'), ('commit', '--quiet', '-m', 'one')):
        subprocess.run(['git', '-C', str(repo), *words], capture_output=True, text=True,
                       check=True, timeout=60)
    return repo


def _head(repo):
    return subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], capture_output=True,
                          text=True, check=True, timeout=60).stdout.strip()


def _commit_under_the_gate(repo):
    (repo / 'src' / 'rsched' / 'late.py').write_text('x = 1\n')
    for words in (('add', '-A'), ('commit', '--quiet', '-m', 'made while the gate ran')):
        subprocess.run(['git', '-C', str(repo), *words], capture_output=True, text=True,
                       check=True, timeout=60)


def _gated(mod, tmp_path, repo, *argv, during=None):
    """Run one gate mode over `repo` through `main()` with every stage faked green, `during`
    called inside the first stage that runs. Returns (exit code, the result file's summary)."""
    pending = [during] if during else []

    def stage(label):
        while pending:
            pending.pop()()
        return _stage(label)

    mod._quality = lambda root, env, python: stage('quality')
    mod._pytest = lambda root, env, evidence, stamp, label, *rest, **kw: stage(label)
    mod._sidecar_preflight = lambda *a, **k: (0, 'sidecar ok')
    with contextlib.redirect_stdout(io.StringIO()):
        code = _main(mod, [str(repo), *argv, '--python', sys.executable])
    [result] = (tmp_path / 'gate-evidence').glob('*.result.json')
    summary = json.loads(result.read_text())
    result.unlink()
    return code, summary


def test_a_release_verdict_names_the_bytes_the_stages_saw_and_the_stages_that_ran(tmp_path):
    """What the merge keys on, read back from a whole release through `main()`: the head, the
    clean tree, this script's hash and every stage that ran — and from a `--from ui` resume,
    the one stage that did."""
    mod, repo = _load(), _tree(tmp_path)
    code, summary = _gated(mod, tmp_path, repo, 'release', '--budget', '9000')
    assert (code, summary['verdict'], summary['mode']) == (0, 'green', 'release')
    assert (summary['commit'], summary['dirty']) == (_head(repo), [])
    assert summary['stages_run'] == ['fast', 'quality', 'ui']
    assert summary['gate_script']['sha256'] == mod._script_identity()['sha256']
    assert summary['root'] == str(repo)

    code, resumed = _gated(_load(), tmp_path, repo, 'release', '--from', 'ui', '--budget', '9000')
    assert (code, resumed['verdict'], resumed['stages_run']) == (0, 'green', ['ui'])


@pytest.mark.parametrize('mode', [('release', '--budget', '9000'), ('quality',), ('tests', '-q')])
def test_a_commit_made_while_the_gate_runs_is_a_red_over_the_head_it_started_on(tmp_path, mode):
    """Every mode reads the tree BEFORE its first stage and again at the end. The verdict
    records the head the stages started on, and a head that moved makes it red: read at the
    end instead, the new head would be recorded as gated by stages that never saw it."""
    mod, repo = _load(), _tree(tmp_path)
    started_on = _head(repo)
    code, summary = _gated(mod, tmp_path, repo, *mode,
                           during=lambda: _commit_under_the_gate(repo))
    assert (code, summary['verdict']) == (1, 'red')
    assert summary['commit'] == started_on != _head(repo)
    assert 'moved under the gate' in summary['stages'][-1]['failed'][0]


@pytest.mark.parametrize('mode', [('release', '--budget', '9000'), ('quality',), ('tests', '-q')])
def test_an_edit_made_while_the_gate_runs_is_a_red(tmp_path, mode):
    mod, repo = _load(), _tree(tmp_path)
    code, summary = _gated(
        mod, tmp_path, repo, *mode,
        during=lambda: (repo / 'src' / 'rsched' / '__init__.py').write_text('edited\n'))
    assert (code, summary['verdict'], summary['dirty']) == (1, 'red', [])
    assert 'changed under the gate' in summary['stages'][-1]['failed'][0]


def test_a_tree_that_became_unreadable_under_the_gate_is_a_red(tmp_path):
    """Clean when the gate started, unreadable when it ended, is a tree that moved: unknown is
    not clean, at the end as at the start."""
    mod, repo = _load(), _tree(tmp_path)
    readings = iter([()])
    mod._tree_dirty = lambda root: next(readings, None)
    code, summary = _gated(mod, tmp_path, repo, 'release', '--budget', '9000')
    assert (code, summary['verdict'], summary['dirty']) == (1, 'red', [])
    assert 'unreadable when it ended' in summary['stages'][-1]['failed'][0]


def test_status_reads_past_a_progress_row_cut_off_mid_write(tmp_path, capsys):
    """A poll of a running gate counts the whole rows of its ledger and skips a torn one: the
    plugin appends with no transaction, and a poll that raised would read as a red."""
    evidence = tmp_path / 'gate-evidence'
    evidence.mkdir()
    whole = json.dumps({'event': 'finish', 'nodeid': 'tests/test_x.py::t'}) + '\n'
    (evidence / '77-release-fast.progress.jsonl').write_text(
        whole + '{"event": "fin\n' + '"a bare string"\n' + whole)
    (evidence / '77-release-fast.log').write_text('2 passed\n')
    code = _main(_load(), [str(SCHEDULER), 'status', '--stamp', '77-release'])
    report = json.loads(capsys.readouterr().out)
    assert (code, report['verdict'], report['stage'], report['tests_finished']) == (
        2, 'running', 'fast', 2)


def test_a_result_file_is_never_found_half_written(tmp_path, monkeypatch):
    """`status` and the merge read a result's existence as "this gate is finished", so it is
    written beside its name and moved into place whole."""
    mod = _load()
    evidence = tmp_path / 'gate-evidence'
    evidence.mkdir()
    seen = []
    real_replace = Path.replace

    def watched(self, target):
        seen.append((self.name, json.loads(self.read_text())['verdict'], Path(target).exists()))
        return real_replace(self, target)

    monkeypatch.setattr(Path, 'replace', watched)
    mod._record_attached(evidence, '9000', SCHEDULER, _stage('tests'))
    assert seen == [('9000.result.json.partial', 'green', False)]
    assert [p.name for p in evidence.iterdir()] == ['9000.result.json']


#: A `git` that never answers and records the signal that ended it. SIGKILL leaves no record.
HANGING_GIT = """#!/bin/sh
trap 'echo TERM >> "$GIT_SIGNALS"; exit 143' TERM
sleep 30 &
wait
"""


def test_a_git_call_out_of_time_is_terminated_and_its_answer_is_unknown(tmp_path, monkeypatch):
    """Git removes its lock files on SIGTERM and cannot on SIGKILL, so the gate ends a git call
    that outlives its clock with the first — and records what it could not read as unknown,
    never as a clean tree."""
    mod, repo = _load(), _tree(tmp_path)
    fake = tmp_path / 'bin'
    fake.mkdir()
    (fake / 'git').write_text(HANGING_GIT)
    (fake / 'git').chmod(0o755)
    monkeypatch.setenv('PATH', f'{fake}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('GIT_SIGNALS', str(tmp_path / 'signals'))
    mod._GIT_TIMEOUT_S = 0.3
    _code, summary = _gated(mod, tmp_path, repo, 'quality')
    assert (summary['commit'], summary['dirty']) == (None, None)
    assert (tmp_path / 'signals').read_text().split() == ['TERM'] * 4


#: A `playwright` that starts nothing, and a browser builder that records where it was found.
STUB_PLAYWRIGHT = """
class _Anything:
    def __call__(self, *a, **k): return self
    def __getattr__(self, name): return self
sync_playwright = _Anything()
"""
STUB_BUILDER = """
class _Page:
    def set_content(self, html): pass
    def title(self): return "Gate preflight"
class _Browser:
    def new_context(self): return self
    def new_page(self): return _Page()
    def close(self): pass
def acquire(playwright, who):
    print("builder:", __file__)
    return _Browser()
"""


def test_the_browser_preflight_launches_through_the_suites_own_builder(tmp_path):
    """The browser comes from the builder the candidate's tree keeps in its support folder."""
    mod, tree = _load(), tmp_path / 'tree'
    home = tree / 'tests' / 'support'
    home.mkdir(parents=True)
    (home / 'browsersource.py').write_text(STUB_BUILDER)
    (tree / 'playwright').mkdir()
    (tree / 'playwright' / '__init__.py').write_text('')
    (tree / 'playwright' / 'sync_api.py').write_text(STUB_PLAYWRIGHT)
    mod._uitest = lambda env, extra: []
    code, text = mod._launch_preflight(tree, dict(os.environ), tmp_path, '1', sys.executable)
    assert code == 0, (tmp_path / '1.preflight.log').read_text()
    found = text.split('builder: ')[1].splitlines()[0]
    assert (tree / found).resolve() == (home / 'browsersource.py').resolve()


@pytest.mark.parametrize(('serial_failed', 'verdict'), [([], 'timeout'), (['tests/p.py::t'], 'red')])
def test_a_stage_that_stopped_at_its_failure_is_never_cleared_as_a_flake(serial_failed, verdict):
    """Exit 2 is an interrupted session: the suite after the failure never ran, so a clean re-run
    of that one test says nothing about it, and the browser stage must not follow."""
    got, calls, _stages, _flaky, _real = _drive(_load(), 'fast', 4000, {
        'fast': _stage('fast', exit_code=2, failed=['tests/p.py::t']),
        'fast-serial': _stage('fast-serial', exit_code=int(bool(serial_failed)),
                              failed=serial_failed),
        'ui': _stage('ui')})
    assert got == verdict
    assert [c['label'] for c in calls] == ['fast', 'fast-serial']
