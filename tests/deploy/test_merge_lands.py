"""Whole merges through `merge`, `plan` and the CLI, against a repository with an origin to push
to: a candidate that is not covered, not current or not exactly one release leaves everything
where it was, one that lands carries its number and its stamp, and a merge that fails puts both
branches back."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import pytest

from gate_builders import git, hang_git
from merge_builders import (
    candidate_to_rebase,
    changelog,
    commit,
    evidence,
    landable,
    merge_to_main,
    own_release,
    pushed_from_elsewhere,
    repo_with_worktree,
    shell_script,
    stamped,
    where,
    with_origin,
)

Refused = merge_to_main.MergeRefused


def _refused(repo: Path, tree: Path, match: str) -> None:
    """The merge is refused for this reason and nothing moved. THROUGH `merge`, because a pin on
    the checker alone stays green when the CALL to it is deleted."""
    before = where(repo, tree)
    with pytest.raises(Refused, match=match):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert where(repo, tree) == before


# ---- what is refused before anything moves -------------------------------------------------

@pytest.mark.parametrize(("field", "value", "match"), [
    ("dirty", ["src/rsched/x.py"], "not clean"),
    ("dirty", None, "unknown is not clean"),
    ("commit", None, "records no commit"),
    ("stages_run", ["ui"], "never ran"),
    ("gate_script", None, "records no gate script hash"),
    ("gate_script", {"path": "/private/copy/candidate_gate.py", "sha256": "0" * 64},
     "not the gate script main holds"),
], ids=["dirty", "unreadable", "no commit", "one stage", "no script", "another script"])
def test_a_stamp_that_does_not_cover_the_candidate_is_refused(tmp_path, monkeypatch, field, value, match):
    repo, tree = landable(tmp_path, monkeypatch)
    stamped(repo, tree, **{field: value})
    _refused(repo, tree, match)


@pytest.mark.parametrize(("module", "stages", "missing"), [
    ("tests/test_new.py", ("quality",), r"\['fast'\] never ran"),
    ("tests/ui/test_new.py", ("quality", "fast"), r"\['ui'\] never ran"),
])
def test_a_new_test_module_under_a_stamp_that_never_ran_it_is_refused(tmp_path, monkeypatch, module, stages,
                                                           missing):
    """A quality stamp runs no test, so a failing one would land on it."""
    repo, tree = with_origin(tmp_path, monkeypatch)
    commit(tree, {module: "def test_x():\n    assert False\n"}, "a test-only candidate")
    stamped(repo, tree, stages_run=list(stages))
    _refused(repo, tree, missing)


def test_a_source_file_renamed_into_prose_under_a_stamp_that_ran_nothing_is_refused(tmp_path, monkeypatch):
    """A rename is a deletion under the old name: read with rename detection the delta is one
    prose file, and it lands with no stage run."""
    repo, tree = with_origin(tmp_path, monkeypatch)
    git(tree, "mv", "src/rsched/core.py", "NOTES.md")
    git(tree, "commit", "--quiet", "-m", "source renamed into a note")
    stamped(repo, tree, stages_run=[])
    _refused(repo, tree, "delta is source")


@pytest.mark.parametrize("gained", ["src/rsched/other.py", "docs/guide.md",
                                    "tests/test_new_leaf.py"])
def test_source_main_gained_under_the_candidate_is_refused(tmp_path, monkeypatch, gained):
    """The stages ran before main gained it, so no stamp of this candidate answers for it: the
    refusal names the way through, never a second stamp this tool does not take."""
    repo, tree = landable(tmp_path, monkeypatch)
    commit(repo, {gained: "y = 2\n"}, "main moved under the candidate")
    _refused(repo, tree, "(?s)main gained .*Rebase onto main, re-gate")


def test_a_hand_made_version_bump_after_the_gate_is_refused(tmp_path, monkeypatch):
    """The two files the merge's own renumbering touches, without its trailer: ungated bytes."""
    repo, tree = landable(tmp_path, monkeypatch)
    commit(tree, {"src/rsched/__init__.py": '__version__ = "0.599.0"\n'}, "a hand bump")
    _refused(repo, tree, "files since are source")


@pytest.mark.parametrize(("files", "match"), [
    # with no header of its own the merge would renumber a release main shipped
    ({"src/rsched/feature.py": "x = 1\n"}, "adds no release header of its own"),
    ({**own_release("0.589.0"), "CHANGELOG.md": changelog("0.589.0", "0.588.0", "0.587.0",
                                                          "0.586.0")}, "adds 2 release headers"),
    ({**own_release("0.588.0"), "CHANGELOG.md": changelog("0.588.0", "0.587.1", "0.586.0")},
     "changed the releases below"),
    # a major is kept only as the next one, carried by the header and the version together
    (own_release("2.0.0"), "the one major a merge keeps is 1.0.0"),
    ({**own_release("1.0.0"), "src/rsched/__init__.py": '__version__ = "0.588.0"\n'},
     "carried by both"),
], ids=["no release", "two", "history edited", "a major too far", "a major half carried"])
def test_a_candidate_that_is_not_exactly_one_release_is_refused(tmp_path, monkeypatch, files, match):
    repo, tree = with_origin(tmp_path, monkeypatch)
    commit(tree, files, "the candidate")
    stamped(repo, tree)
    _refused(repo, tree, match)


@pytest.mark.parametrize(("parked", "match"), [("repo", "not main"), ("tree", "not audit/cand")])
def test_a_checkout_that_holds_another_branch_is_refused(tmp_path, monkeypatch, parked, match):
    """The fast-forward lands on whatever the main checkout holds, and the rebase and the
    numbering on whatever the tree does."""
    repo, tree = landable(tmp_path, monkeypatch)
    git({"repo": repo, "tree": tree}[parked], "checkout", "--quiet", "-b", "parked")
    _refused(repo, tree, match)


def test_the_tree_that_holds_main_as_its_own_candidate_is_refused(tmp_path):
    repo, _tree = repo_with_worktree(tmp_path)
    evidence(repo, "111", {"verdict": "green", "root": str(repo)})
    _refused(repo, repo, "same directory")


def test_an_origin_ahead_of_local_main_is_refused(tmp_path, monkeypatch):
    """The number would be read from a main that is not the newest, and every push rejected."""
    repo, tree = landable(tmp_path, monkeypatch)
    pushed_from_elsewhere(tmp_path)
    _refused(repo, tree, "holds commits local main")


# ---- what the merge reads ------------------------------------------------------------------

def test_a_file_both_sides_changed_and_one_main_renamed_away_are_source(tmp_path, monkeypatch):
    """The stamp judged the candidate's version of a file, never main's change to the same one."""
    repo, tree = landable(tmp_path, monkeypatch)
    commit(repo, {"src/rsched/feature.py": "x = 2\n"}, "main changed the same file")
    git(repo, "mv", "src/rsched/core.py", "NOTES.md")
    git(repo, "commit", "--quiet", "-m", "main renamed source into a note")
    delta = merge_to_main.plan(repo, tree, "audit/cand")["delta"]
    assert (delta["kind"], delta["files"]) == (
        "source", ["NOTES.md", "src/rsched/core.py", "src/rsched/feature.py"])
    _refused(repo, tree, "main gained source")


# ---- a merge that lands --------------------------------------------------------------------

@pytest.mark.parametrize(("written", "lands", "subject"), [
    ("0.590.0", "0.588.0", "The merge assigns this candidate 0.588.0"),
    ("0.588.0", "0.588.0", "The merge records the gate of this candidate, already 0.588.0"),
    # a major is a decision the candidate carries, never renumbered to the next minor
    ("1.0.0", "1.0.0", "The merge records the gate of this candidate, already 1.0.0"),
], ids=["moved", "already right", "a major"])
def test_a_merge_lands_whether_or_not_the_number_has_to_move(tmp_path, monkeypatch, written,
                                                             lands, subject):
    """A candidate that already carries its number changes no byte when it is renumbered, and the
    commit that records its stamp must still be made, though git calls it empty."""
    repo, tree = with_origin(tmp_path, monkeypatch)
    today = merge_to_main.time.strftime("%Y-%m-%d")
    commit(tree, {"src/rsched/feature.py": "x = 1\n", **own_release(written, top_date=today)},
           "the candidate")
    stamped(repo, tree)
    assert merge_to_main.plan(repo, tree, "audit/cand")["version"] == lands

    out = merge_to_main.merge(repo, tree, "audit/cand", "111")

    assert out["version"] == out["served_version"] == lands
    assert out["commit"] == out["origin"]
    assert git(repo, "show", "main:CHANGELOG.md").splitlines()[2] == f"## [{lands}] — {today}"
    assert f'"{lands}"' in (repo / "src/rsched/__init__.py").read_text(encoding="utf-8")
    assert git(repo, "log", "-1", "--format=%s", "main") == subject
    assert "Merge-gate-stamp: 111" in git(repo, "log", "-1", "--format=%b", "main")


def test_a_candidate_lands_over_a_root_note_main_gained(tmp_path, monkeypatch):
    """No test reads it, so the stamp still answers; the candidate is rebased over it."""
    repo, tree = candidate_to_rebase(tmp_path, monkeypatch)
    landed = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert (landed["delta"]["kind"], landed["version"]) == ("prose", "0.588.0")
    assert (repo / "src/rsched/feature.py").exists() and (repo / "NOTES.txt").exists()


def test_a_dry_run_changes_nothing(tmp_path, monkeypatch):
    """It runs the checks and stops: no rebase of the candidate, no lease, no fetch."""
    repo, tree = candidate_to_rebase(tmp_path, monkeypatch)
    before = where(repo, tree)
    out = merge_to_main.merge(repo, tree, "audit/cand", "111", dry_run=True)
    assert (out["dry_run"], out["version"]) == (True, "0.588.0")
    assert where(repo, tree) == before
    assert not (tmp_path / "merge.lock").exists()


def test_plan_reads_and_writes_nothing(tmp_path, monkeypatch):
    """`plan` answers from the refs and objects the repository already holds: it fetches
    nothing, takes no lease and leaves both trees and every ref exactly as they were."""
    repo, tree = landable(tmp_path, monkeypatch)
    pushed_from_elsewhere(tmp_path)

    def state() -> tuple[str, ...]:
        return (git(repo, "for-each-ref"), git(repo, "status", "--porcelain"),
                git(tree, "status", "--porcelain"),
                str(sorted(p.name for p in (repo / ".git").iterdir())))

    before = state()
    out = merge_to_main.plan(repo, tree, "audit/cand")
    assert out["version"] == "0.588.0" and out["delta"]["kind"] == "prose"
    assert state() == before
    assert not (tmp_path / "merge.lock").exists()


def test_main_moving_while_the_merge_waits_for_the_lease_is_seen(tmp_path, monkeypatch):
    """Every check that reads main runs again once the lease is held: a source change main
    gained during the wait is not landed on a stamp that never saw it."""
    repo, tree = landable(tmp_path, monkeypatch)
    real = merge_to_main.leased

    @contextlib.contextmanager
    def after_a_wait():
        commit(repo, {"src/rsched/other.py": "y = 2\n"}, "main moved during the wait")
        git(repo, "push", "--quiet", "origin", "main")
        with real():
            yield

    monkeypatch.setattr(merge_to_main, "leased", after_a_wait)
    with pytest.raises(Refused, match="main gained source"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert git(repo, "log", "-1", "--format=%s", "main") == "main moved during the wait"
    assert "the candidate" in git(tree, "log", "-1", "--format=%s")


def test_a_rebase_conflict_is_aborted_and_the_tree_is_as_it_was(tmp_path, monkeypatch):
    repo, tree = with_origin(tmp_path, monkeypatch)
    commit(tree, {"NOTES.md": "the candidate's words\n", "src/rsched/feature.py": "x = 1\n",
                   **own_release("0.590.0")}, "the candidate")
    stamped(repo, tree)
    head = git(tree, "rev-parse", "HEAD")
    commit(repo, {"NOTES.md": "main's words\n"}, "main wrote the same note")
    git(repo, "push", "--quiet", "origin", "main")
    for _attempt in range(2):
        with pytest.raises(Refused, match="The rebase was aborted"):
            merge_to_main.merge(repo, tree, "audit/cand", "111")
        assert git(tree, "rev-parse", "HEAD") == head
        assert git(tree, "status", "--porcelain") == ""
        assert not Path(git(tree, "rev-parse", "--path-format=absolute", "--git-path",
                             "rebase-merge")).exists()


def test_a_push_that_arrived_before_its_connection_dropped_has_landed(tmp_path, monkeypatch):
    """Git reports a failure the origin does not share. Putting main back would leave it behind
    the release it shipped, so the origin's answer decides."""
    repo, tree = landable(tmp_path, monkeypatch)
    real = merge_to_main.git

    def dropped(where: Path, *args: str, check: bool = True) -> str:
        out = real(where, *args, check=check)
        if args[0] == "push":
            # The tracking ref is not updated either when the answer never came back.
            real(where, "update-ref", "refs/remotes/origin/main", "main~2")
            raise Refused("git push failed: the remote end hung up")
        return out

    monkeypatch.setattr(merge_to_main, "git", dropped)
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert out["version"] == "0.588.0"
    assert out["commit"] == out["origin"] == git(repo, "rev-parse", "main")
    assert git(tmp_path / "origin.git", "rev-parse", "main") == out["commit"]


def test_a_candidate_local_main_already_holds_is_recognised_not_renumbered(tmp_path,
                                                                          monkeypatch):
    """An attempt that died between the fast-forward and the push leaves the candidate inside
    local main. Merging it again would number it above itself; it is named instead."""
    repo, tree = landable(tmp_path, monkeypatch)
    git(repo, "merge", "--quiet", "--ff-only", "audit/cand")
    held = git(repo, "rev-parse", "main")
    with pytest.raises(Refused, match="main already holds audit/cand"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert git(repo, "rev-parse", "main") == held


def test_a_merge_lands_through_the_command_line(tmp_path, monkeypatch, capsys):
    """The call shape the callers use: exit 0, the assigned number in the JSON, and the
    one-line answer when JSON was not asked for."""
    repo, tree = landable(tmp_path, monkeypatch)
    argv = ["--repo", str(repo), "--tree", str(tree), "--branch", "audit/cand"]
    assert merge_to_main.main(["plan", *argv]) == 0
    assert capsys.readouterr().out.startswith("plan: 0.588.0 · delta prose · owes nothing")
    assert merge_to_main.main(["merge", *argv, "--gate-stamp", "111", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["version"], out["served_version"], out["gate_stamp"]) == (
        "0.588.0", "0.588.0", "111")
    assert out["commit"] == out["origin"] == git(repo, "rev-parse", "main")
    assert merge_to_main.main(["merge", *argv, "--gate-stamp", "nosuch"]) == 1


@pytest.mark.parametrize("prepared", [landable, candidate_to_rebase], ids=["current", "rebased"])
def test_a_failed_push_puts_both_branches_back_and_the_retry_lands_the_same_number(
        tmp_path, monkeypatch, prepared):
    """Left ahead, local main would read the candidate's own number as shipped and the retry
    would land the one above it. The candidate goes back to the commit it came with."""
    repo, tree = prepared(tmp_path, monkeypatch)
    before = where(repo, tree)
    hook = tmp_path / "origin.git/hooks/pre-receive"
    shell_script(hook, "echo refused by the origin >&2\nexit 1")
    _refused(repo, tree, "nothing landed")
    assert git(repo, "rev-parse", "origin/main") == before[0]
    assert '"0.587.0"' in (repo / "src/rsched/__init__.py").read_text(encoding="utf-8")

    hook.unlink()
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")

    assert (out["version"], out["commit"]) == ("0.588.0", out["origin"])
    log = git(repo, "show", "main:CHANGELOG.md")
    assert [".".join(found[:3]) for found in merge_to_main.HEADER.findall(log)] == [
        "0.588.0", "0.587.0", "0.586.0"]


def test_the_renumbering_an_interrupted_attempt_left_is_this_gates_own(tmp_path, monkeypatch):
    """It changes the version after the gated head, which is source by every other reading; its
    trailer names this stamp, so the retry lands."""
    repo, tree = landable(tmp_path, monkeypatch)
    commit(tree, {"src/rsched/__init__.py": '__version__ = "0.588.0"\n'},
           "The merge assigns this candidate 0.588.0\n\nMerge-gate-stamp: 111\n")
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert out["commit"] == out["origin"]


@pytest.mark.slow
def test_a_git_call_out_of_time_is_terminated_never_killed_outright(tmp_path, monkeypatch):
    """Git removes its lock files on SIGTERM and cannot on SIGKILL, so a call that outlives its
    clock is ended by the first and the merge refuses, naming the call."""
    repo, tree = repo_with_worktree(tmp_path)
    signals = hang_git(tmp_path, monkeypatch)
    monkeypatch.setattr(merge_to_main, "GIT_TIMEOUT_S", 0.3)
    with pytest.raises(Refused, match="did not finish in"):
        merge_to_main.plan(repo, tree, "audit/cand")
    assert signals() == ["TERM"]
