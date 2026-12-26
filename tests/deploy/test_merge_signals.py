"""A merge ended by a signal, or failing late by itself: wherever it was, both branches go back or
the release is reported as landed or unknown, no child outlives the tool, and the lease is held
until it is all over. A signalled one runs the CLI in a process of its own, because the signal has
to reach the tool and not pytest. What sends it is a stand-in `git` or a hook, from inside the step
under test, so no test guesses at a moment with a sleep."""

from __future__ import annotations

import contextlib
import fcntl
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from gate_builders import git
from merge_builders import (
    MERGE,
    candidate_to_rebase,
    landable,
    merge_to_main,
    shell_script,
    where,
)

pytestmark = pytest.mark.slow

#: The CLI with a lease of the test's own, never the box's, and a short wait for a hung checkout.
CLI = """
import importlib.util, os, pathlib, sys
spec = importlib.util.spec_from_file_location("merge_to_main", sys.argv[1])
tool = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = tool
spec.loader.exec_module(tool)
tool.LEASE, tool.SETTLE_S = pathlib.Path(sys.argv[2]), 0.3
os.environ["TOOL"] = str(os.getpid())
sys.exit(tool.main(sys.argv[3:]))
"""


#: Signals the tool, then hangs; when it is ended itself, it takes a moment and records whether
#: the lease was still held. Its stderr is discarded: the git that read it is gone by then, and the
#: shell's own "Terminated" about a call ended in the trap would kill it with SIGPIPE first.
SIGNAL_AND_HANG = """
exec 2> /dev/null
trap 'sleep 0.4; flock -n "$LEASE" true && echo free >> "$SEEN" || echo held >> "$SEEN"; exit 1' TERM
kill -TERM "$TOOL"
sleep 20 &
wait
"""


def _standin_git(tmp_path: Path, body: str) -> None:
    """A `git` that runs `body` first, with the call's verb in `$verb`, then the real git."""
    shell_script(tmp_path / "bin/git", f'verb=$3\n{body}\nexec "$REAL" "$@"')


def _cli(tmp_path: Path, repo: Path, tree: Path, verb: str = "merge",
         *extra: str) -> subprocess.Popen[str]:
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}",
           "REAL": shutil.which("git") or "git", "LEASE": str(tmp_path / "merge.lock"),
           "SEEN": str(tmp_path / "seen"), "MERGE_UNDER_TEST": str(tmp_path)}
    return subprocess.Popen(
        [sys.executable, "-c", CLI, str(MERGE), str(tmp_path / "merge.lock"), verb,
         "--repo", str(repo), "--tree", str(tree), "--branch", "audit/cand", *extra],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, env=env)


def _left_alive(tmp_path: Path) -> list[str]:
    """Every live process the tool started, whatever group or session it moved to: they all
    inherited the marker in its environment."""
    marker, found = f"MERGE_UNDER_TEST={tmp_path}\0".encode(), []
    for entry in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(OSError):
            if marker in (entry / "environ").read_bytes():
                found.append((entry / "cmdline").read_text(encoding="utf-8"))
    return found


def _ended(tmp_path: Path, repo: Path, tree: Path) -> str:
    """Run a merge that is signalled on the way and return its exit line, once it is shown to
    have exited 1 with no process left and its lease free."""
    proc = _cli(tmp_path, repo, tree, "merge", "--gate-stamp", "111")
    proc.wait(timeout=30)
    left = _left_alive(tmp_path)
    assert left == [], "a child outlived the tool"
    said = proc.communicate(timeout=30)[1]
    assert proc.returncode == 1, said
    with (tmp_path / "merge.lock").open("a+") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return said


def _lands_now(tmp_path: Path, repo: Path, tree: Path) -> None:
    """The promise in the exit line: the same stamp merges once nothing is in the way."""
    shutil.rmtree(tmp_path / "bin", ignore_errors=True)
    shutil.rmtree(repo / ".git/hooks", ignore_errors=True)
    shutil.rmtree(tmp_path / "origin.git/hooks", ignore_errors=True)
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert out["version"] == "0.588.0" and out["commit"] == out["origin"]


def test_a_signal_during_the_rebase_puts_the_candidate_back(tmp_path, monkeypatch):
    """The hook hangs with the rebase half done and the tree's HEAD detached."""
    repo, tree = candidate_to_rebase(tmp_path, monkeypatch)
    before = where(repo, tree)
    shell_script(repo / ".git/hooks/post-checkout", SIGNAL_AND_HANG)
    said = _ended(tmp_path, repo, tree)
    assert "SIGTERM ended the merge during git rebase" in said and "nothing landed" in said
    assert where(repo, tree) == before
    assert set((tmp_path / "seen").read_text(encoding="utf-8").split()) == {"held"}
    _lands_now(tmp_path, repo, tree)


@pytest.mark.parametrize("name", ["TERM", "HUP", "INT"])
def test_a_signal_as_the_rebase_finishes_puts_the_candidate_back(tmp_path, monkeypatch, name):
    """The branch has moved by then, so aborting a rebase is not enough."""
    repo, tree = candidate_to_rebase(tmp_path, monkeypatch)
    before = where(repo, tree)
    _standin_git(tmp_path, f"""if [ "$verb" = rebase ]; then
        "$REAL" "$@"; code=$?; kill -{name} "$TOOL"; exit $code; fi""")
    said = _ended(tmp_path, repo, tree)
    assert f"SIG{name} ended the merge" in said and "nothing landed" in said
    assert where(repo, tree) == before
    _lands_now(tmp_path, repo, tree)


def test_a_signal_before_the_rebase_starts_keeps_edits_in_the_candidate_tree(tmp_path,
                                                                             monkeypatch):
    """Git refuses to rebase over uncommitted work; a put-back must not discard it instead."""
    repo, tree = candidate_to_rebase(tmp_path, monkeypatch)
    (tree / "src/rsched/feature.py").write_text("x = 'uncommitted'\n", encoding="utf-8")
    _standin_git(tmp_path, f'if [ "$verb $4" = "rebase main" ]; then {SIGNAL_AND_HANG} fi')
    assert "nothing landed" in _ended(tmp_path, repo, tree)
    assert "uncommitted" in (tree / "src/rsched/feature.py").read_text(encoding="utf-8")


def test_a_signal_between_the_fast_forward_and_the_push_puts_main_back(tmp_path, monkeypatch):
    repo, tree = candidate_to_rebase(tmp_path, monkeypatch)
    before = where(repo, tree)
    shell_script(repo / ".git/hooks/post-merge", 'kill -TERM "$TOOL"')
    _standin_git(tmp_path, '[ "$verb" = push ] && echo pushed >> "$SEEN"')
    said = _ended(tmp_path, repo, tree)
    assert "SIGTERM ended the merge" in said and "nothing landed" in said
    assert where(repo, tree) == before
    assert git(tmp_path / "origin.git", "rev-parse", "main") == before[0]
    assert not (tmp_path / "seen").exists(), "the push was started after the signal"
    _lands_now(tmp_path, repo, tree)


def test_a_signal_during_the_push_ends_it_before_the_lease_is_free(tmp_path, monkeypatch):
    """The origin's hook hangs in a process group of its own, as a hook under `timeout` does. It
    is ended while the lease is held, and origin, asked then, does not hold the release."""
    repo, tree = landable(tmp_path, monkeypatch)
    before = where(repo, tree)
    shell_script(tmp_path / "slow", SIGNAL_AND_HANG)
    shell_script(tmp_path / "origin.git/hooks/pre-receive", f'timeout 20 "{tmp_path / "slow"}"')
    said = _ended(tmp_path, repo, tree)
    assert "SIGTERM ended the merge during git push" in said and "nothing landed" in said
    assert "read origin's main before merging again" in said
    assert where(repo, tree) == before
    assert git(tmp_path / "origin.git", "rev-parse", "main") == before[0]
    assert set((tmp_path / "seen").read_text(encoding="utf-8").split()) == {"held"}
    _lands_now(tmp_path, repo, tree)


#: A push that arrives and then does not return.
PUSH_ARRIVES = f"""if [ "$verb" = push ]; then
"$REAL" "$@"; touch "$SEEN.pushed"; {SIGNAL_AND_HANG} fi
"""


def test_a_signalled_push_that_origin_took_is_not_taken_back(tmp_path, monkeypatch):
    repo, tree = landable(tmp_path, monkeypatch)
    _standin_git(tmp_path, PUSH_ARRIVES)
    said = _ended(tmp_path, repo, tree)
    held = git(tmp_path / "origin.git", "rev-parse", "main")
    assert "the release LANDED" in said and held[:12] in said and "back at" not in said
    assert git(repo, "rev-parse", "main") == held == git(repo, "rev-parse", "audit/cand")


def test_a_signalled_push_that_origin_cannot_answer_for_is_unknown(tmp_path, monkeypatch):
    """The connection is gone and the tracking ref never moved. Nothing on this side says
    whether the release landed, so nothing is undone and the caller is sent to origin."""
    repo, tree = landable(tmp_path, monkeypatch)
    _standin_git(tmp_path, PUSH_ARRIVES.replace(
        'touch "$SEEN.pushed"', 'touch "$SEEN.pushed"; "$REAL" -C "$2" update-ref '
        'refs/remotes/origin/main main~2') + '[ "$verb" = fetch ] && [ -e "$SEEN.pushed" ] && exit 1')
    said = _ended(tmp_path, repo, tree)
    assert "UNKNOWN" in said and "Read origin's main" in said
    assert "back at" not in said and "nothing landed" not in said
    assert git(repo, "rev-parse", "main") == git(tmp_path / "origin.git", "rev-parse", "main")


def test_a_push_ended_by_the_same_signal_as_the_tool_is_unknown_too(tmp_path, monkeypatch):
    """Stopping a whole service signals git as well, so the push fails by itself before the tool
    can end it. That is still a cut push and not one origin refused."""
    repo, tree = landable(tmp_path, monkeypatch)
    _standin_git(tmp_path, """if [ "$verb" = push ]; then
        "$REAL" "$@"; touch "$SEEN.pushed"
        "$REAL" -C "$2" update-ref refs/remotes/origin/main main~2
        kill -TERM "$TOOL"; exit 143; fi
        [ "$verb" = fetch ] && [ -e "$SEEN.pushed" ] && exit 1""")
    said = _ended(tmp_path, repo, tree)
    assert "SIGTERM ended the merge during git push" in said and "UNKNOWN" in said
    assert "back at" not in said and "nothing landed" not in said
    assert git(repo, "rev-parse", "main") == git(tmp_path / "origin.git", "rev-parse", "main")


def test_a_second_signal_does_not_cut_the_put_back_short(tmp_path, monkeypatch):
    """Every git call of the put-back is met by another signal and still runs to its end."""
    repo, tree = landable(tmp_path, monkeypatch)
    before = where(repo, tree)
    shell_script(tmp_path / "origin.git/hooks/pre-receive", f'touch "$SEEN.push"\n{SIGNAL_AND_HANG}')
    _standin_git(tmp_path, """if [ -e "$SEEN.push" ]; then
        kill -TERM "$TOOL"; kill -HUP "$TOOL"; kill -INT "$TOOL"; sleep 0.3; fi""")
    said = _ended(tmp_path, repo, tree)
    assert "nothing landed" in said
    assert where(repo, tree) == before


def test_a_signal_after_the_push_reports_the_release_as_landed(tmp_path, monkeypatch):
    repo, tree = landable(tmp_path, monkeypatch)
    _standin_git(tmp_path, """[ -e "$SEEN.push" ] && kill -TERM "$TOOL"
        [ "$verb" = push ] && touch "$SEEN.push" """)
    said = _ended(tmp_path, repo, tree)
    assert "came after the push, and the release LANDED" in said
    assert git(repo, "rev-parse", "main") == git(tmp_path / "origin.git", "rev-parse", "main")


def test_a_signal_while_waiting_for_the_lease_moves_nothing(tmp_path, monkeypatch):
    repo, tree = landable(tmp_path, monkeypatch)
    before = where(repo, tree)
    with (tmp_path / "merge.lock").open("a+") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        proc = _cli(tmp_path, repo, tree, "merge", "--gate-stamp", "111")
        while str(tmp_path / "merge.lock") not in _open_files(proc.pid):
            assert proc.poll() is None, "the merge did not wait for the lease"
            time.sleep(0.05)
        proc.send_signal(signal.SIGTERM)
        said = proc.communicate(timeout=30)[1]
    assert proc.returncode == 1 and "nothing had moved" in said
    assert where(repo, tree) == before


def _open_files(pid: int) -> set[str]:
    found = set()
    for link in Path(f"/proc/{pid}/fd").glob("*"):
        with contextlib.suppress(OSError):
            found.add(str(link.readlink()))
    return found


@pytest.mark.parametrize("call", [("plan",), ("merge", "--gate-stamp", "111", "--dry-run")])
def test_a_signalled_plan_or_dry_run_writes_nothing(tmp_path, monkeypatch, call):
    repo, tree = landable(tmp_path, monkeypatch)
    before = (git(repo, "for-each-ref"), where(repo, tree))
    _standin_git(tmp_path, 'if [ "$verb" = merge-base ]; then kill -TERM "$TOOL"; sleep 20; fi')
    proc = _cli(tmp_path, repo, tree, *call)
    said = proc.communicate(timeout=30)[1]
    assert proc.returncode == 1 and "nothing had moved" in said
    assert (git(repo, "for-each-ref"), where(repo, tree)) == before
    assert _left_alive(tmp_path) == [] and not (tmp_path / "merge.lock").exists()


# ---- a merge that fails with no signal --------------------------------------------------------
#
# The same three answers, from the same code: put back, LANDED, UNKNOWN.

#: A push that arrived although git reports a failure, the tracking ref left where it was.
PUSH_LOOKS_FAILED = """if [ "$verb" = push ]; then
    "$REAL" "$@"; touch "$SEEN.pushed"
    "$REAL" -C "$2" update-ref refs/remotes/origin/main main~2; exit 128; fi
"""
#: From the push on, origin cannot be asked.
THEN_ORIGIN_IS_GONE = '[ "$verb" = fetch ] && [ -e "$SEEN.pushed" ] && exit 1'


def test_a_failed_push_that_origin_cannot_answer_for_is_unknown(tmp_path, monkeypatch):
    """The connection that dropped the push drops the question too. Putting main back would
    report that nothing landed over a release origin holds."""
    repo, tree = landable(tmp_path, monkeypatch)
    _standin_git(tmp_path, PUSH_LOOKS_FAILED + THEN_ORIGIN_IS_GONE)
    said = _ended(tmp_path, repo, tree)
    assert "UNKNOWN" in said and "Read origin's main" in said
    assert "back at" not in said and "nothing landed" not in said
    held = git(tmp_path / "origin.git", "rev-parse", "main")
    assert git(repo, "rev-parse", "main") == held == git(repo, "rev-parse", "audit/cand")


def _push_out_of_time(monkeypatch, seconds: float) -> None:
    """Give the push alone a clock of `seconds`."""
    real = merge_to_main._run_git

    def timed(repo: Path, args: tuple[str, ...], timeout: float | None = None):
        return real(repo, args, seconds if args[0] == "push" else timeout)

    monkeypatch.setattr(merge_to_main, "_run_git", timed)


def test_a_push_out_of_time_is_put_back_once_origin_says_it_holds_nothing(tmp_path, monkeypatch):
    """Origin's answer decides, and the caller is told what it cannot rule out: what origin had
    already received can still finish there."""
    repo, tree = landable(tmp_path, monkeypatch)
    before = where(repo, tree)
    shell_script(tmp_path / "origin.git/hooks/pre-receive", "sleep 20")
    _push_out_of_time(monkeypatch, 1)
    with pytest.raises(merge_to_main.MergeRefused) as refused:
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    said = str(refused.value)
    assert "did not finish in" in said and "nothing landed" in said
    assert "read origin's main before merging again" in said
    assert where(repo, tree) == before
    _lands_now(tmp_path, repo, tree)


def test_a_push_out_of_time_with_origin_gone_is_unknown(tmp_path, monkeypatch):
    repo, tree = landable(tmp_path, monkeypatch)
    shell_script(tmp_path / "origin.git/hooks/pre-receive", f'mv "{tmp_path / "origin.git"}" '
                                                       f'"{tmp_path / "gone.git"}"; sleep 20')
    _push_out_of_time(monkeypatch, 1)
    with pytest.raises(merge_to_main.MergeRefused, match="UNKNOWN") as refused:
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert "nothing landed" not in str(refused.value)
    assert git(repo, "rev-parse", "main") == git(repo, "rev-parse", "audit/cand")


def test_a_version_file_that_cannot_be_written_puts_the_candidate_back(tmp_path, monkeypatch):
    """The disk fills between the two files: the candidate is rebased, half numbered, and
    nothing is committed. That is undone like every other failure on the way."""
    repo, tree = candidate_to_rebase(tmp_path, monkeypatch)
    before = where(repo, tree)
    real = Path.write_text

    def full(self: Path, *args, **kwargs):
        if self == tree / merge_to_main.VERSION_FILE:
            raise OSError(28, "No space left on device")
        return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", full)
        with pytest.raises(merge_to_main.MergeRefused, match=r"No space left.*nothing landed"):
            merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert where(repo, tree) == before
    _lands_now(tmp_path, repo, tree)


def test_a_push_that_cannot_be_read_back_still_says_the_release_landed(tmp_path, monkeypatch):
    """Git took the push, so origin holds the release; only the check after it failed."""
    repo, tree = landable(tmp_path, monkeypatch)
    _standin_git(tmp_path, '[ "$verb" = push ] && touch "$SEEN.pushed"\n' + THEN_ORIGIN_IS_GONE)
    said = _ended(tmp_path, repo, tree)
    held = git(tmp_path / "origin.git", "rev-parse", "main")
    assert "the release LANDED" in said and held[:12] in said and "back at" not in said
    assert git(repo, "rev-parse", "main") == held == git(repo, "rev-parse", "audit/cand")


def test_a_push_on_top_of_the_release_does_not_unland_it(tmp_path, monkeypatch):
    """Another push may follow before origin is read back: its main is then past the release and
    still holds it."""
    repo, tree = landable(tmp_path, monkeypatch)
    origin = tmp_path / "origin.git"
    who = "-c user.name=other -c user.email=other@example.invalid"
    shell_script(origin / "hooks/post-receive", 'read -r _ new ref\n'
            f'next=$(git {who} commit-tree "$new^{{tree}}" -p "$new" -m "pushed on top")\n'
            'git update-ref "$ref" "$next"')
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert out["commit"] == git(repo, "rev-parse", "main")
    assert out["origin"] == git(origin, "rev-parse", "main") != out["commit"]
