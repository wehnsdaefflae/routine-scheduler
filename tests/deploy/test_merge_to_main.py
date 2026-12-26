"""The merge step, driven through `merge`, `plan` and the CLI in throwaway repositories with a
local origin: which stamps it accepts, what main may gain under a candidate, the number a
release lands as, and that a merge which fails, or is ended by a signal, leaves both branches
where it found them and says so."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

MERGE = Path(__file__).resolve().parents[2] / "deploy/merge-to-main.py"


def _load():
    """The script, imported by path — and REGISTERED, which a dataclass inside it requires.

    `@dataclass` resolves `cls.__module__` through `sys.modules` to find a `KW_ONLY` sentinel,
    so a module that was executed but never registered raises `AttributeError: 'NoneType' object
    has no attribute '__dict__'` at class-creation time, which pytest reports as a COLLECTION
    error with no test having run.
    """
    spec = importlib.util.spec_from_file_location("merge_to_main", MERGE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


merge_to_main = _load()


def _changelog(*versions: str) -> str:
    body = "\n\n".join(f"## [{v}] — 2026-11-22\n\n### Fixed\n- something" for v in versions)
    return f"# Changelog\n\n{body}\n"


# ---- the version is assigned at MERGE time ----------------------------------------------

def test_the_next_version_is_the_minor_above_what_main_already_shipped():
    assert merge_to_main.next_version(_changelog("0.583.0", "0.582.0")) == "0.584.0"


def test_a_candidate_whose_number_main_took_is_renumbered_above_it():
    """The whole point: a candidate that called itself 0.581.0 while main shipped 0.583.0 lands
    as 0.584.0 without anyone resolving a conflict by hand."""
    main_log = _changelog("0.583.0", "0.582.0", "0.581.0")
    candidate = _changelog("0.581.0", "0.580.0")
    version = merge_to_main.next_version(main_log)
    log, init = merge_to_main.renumber(candidate, '__version__ = "0.581.0"\n',
                                       version, "2026-11-22")
    assert version == "0.584.0"
    assert log.splitlines()[2] == "## [0.584.0] — 2026-11-22"
    assert init.strip() == '__version__ = "0.584.0"'


def test_only_the_top_header_is_renumbered():
    """Every header below the top is history main already carries; rewriting one would make the
    file repeat a version, which the repo's own policy test reads the whole file to catch."""
    log, _ = merge_to_main.renumber(_changelog("0.581.0", "0.580.0"),
                                    '__version__ = "0.581.0"\n', "0.584.0", "2026-11-22")
    assert "## [0.584.0] — 2026-11-22" in log
    assert "## [0.580.0] — 2026-11-22" in log
    assert "## [0.581.0]" not in log


def test_the_renumbered_file_still_matches_the_header_grammar_the_policy_test_pins():
    log, _ = merge_to_main.renumber(_changelog("0.581.0"), '__version__ = "0.581.0"\n',
                                    "0.584.0", "2026-11-22")
    assert merge_to_main.HEADER.search(log).groups() == ("0", "584", "0", "2026-11-22")


def test_a_changelog_with_no_release_header_is_refused_not_guessed():
    with pytest.raises(merge_to_main.MergeRefused):
        merge_to_main.next_version("# Changelog\n\nnothing shipped yet\n")


def test_a_version_declared_twice_or_never_is_refused():
    """`__version__` is the single source of truth; two of them means the rewrite would leave
    one behind, and none means this is not the file the caller thinks it is."""
    for init in ("x = 1\n", '__version__ = "a"\n__version__ = "b"\n'):
        with pytest.raises(merge_to_main.MergeRefused):
            merge_to_main.renumber(_changelog("0.581.0"), init, "0.584.0", "2026-11-22")


# ---- the re-gate rule is code, not judgement --------------------------------------------

def test_a_prose_only_delta_owes_no_re_gate():
    """Prose no test OPENS: a document at the repository root that the suite holds to no
    contract. A document the suite reads as data is not in this class."""
    delta = merge_to_main.classify(["README.md", "NOTES.txt"])
    assert delta.kind == "prose"
    assert "nothing" in delta.owes
    assert delta.owed_stages == ()


def test_leaf_test_modules_owe_only_themselves_and_quality():
    delta = merge_to_main.classify(["tests/engine/loop/test_loop.py", "tests/ui/run/test_flows.py", "README.md"])
    assert delta.kind == "tests"
    assert delta.modules == ["tests/engine/loop/test_loop.py", "tests/ui/run/test_flows.py"]
    assert "quality" in delta.owes


def test_a_leaf_test_module_owes_the_stage_that_runs_it():
    """A module nobody ran is not covered by a lint pass: a leaf outside the browser directory
    owes the fast stage, one inside it the browser stage, and both owe quality."""
    assert merge_to_main.classify(["tests/engine/loop/test_loop.py"]).owed_stages == ("quality", "fast")
    assert merge_to_main.classify(["tests/ui/run/test_flows.py"]).owed_stages == ("quality", "ui")
    assert merge_to_main.classify(["src/rsched/x.py"]).owed_stages == ("quality", "fast", "ui")


@pytest.mark.parametrize("name", [
    "src/rsched/engine/loop/loop.py",          # source anything reaches
    "static/components/transcript/transcript.js",    # the browser suite executes it
    "tests/conftest.py",                  # every test is handed its fixtures
    "tests/ui/conftest.py",               # the same, for the browser suite
    "tests/support/helpers.py",                   # a shared builder many modules import
    "tests/support/ui_helpers.py",                # the browser suite's own shared helper
    "tests/support/scripted_run.py",              # any builder module, named in no list
    "tests/support/production_guard.py",          # a floor the conftest imports into every test
    "pyproject.toml",                     # config: the lint gates and the suite's own options
    "Dockerfile",                         # the interpreter the tests run on
])
def test_anything_that_reaches_every_test_owes_a_full_re_gate(name):
    delta = merge_to_main.classify(["docs/a.md", name])
    assert delta.kind == "source", f"{name} was classed {delta.kind}"
    assert "full re-gate" in delta.owes


def test_an_unmoved_main_owes_nothing_at_all():
    delta = merge_to_main.classify([])
    assert delta.kind == "prose"
    assert delta.files == []


def test_the_class_is_the_most_expensive_file_in_the_delta():
    """A delta is answered as a whole: one source file among fifty prose files still owes the
    full suite, because the cheap answer would skip exactly the file that can break it."""
    files = [f"docs/{n}.md" for n in range(50)] + ["src/rsched/engine/loop/loop.py"]
    assert merge_to_main.classify(files).kind == "source"


# ---- the lease is taken only by a green candidate ---------------------------------------

def _evidence(tmp_path: Path, stamp: str, summary: dict) -> Path:
    evidence = tmp_path / ".audit-wt" / ".gate-evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / f"{stamp}.result.json").write_text(json.dumps(summary), encoding="utf-8")
    return tmp_path


def test_a_green_stamp_over_this_tree_is_accepted(tmp_path):
    tree = tmp_path / "wt"
    tree.mkdir()
    repo = _evidence(tmp_path, "111", {"verdict": "green", "root": str(tree)})
    assert merge_to_main.gate_verdict(repo, "111", tree)["verdict"] == "green"


def test_a_flaky_stamp_is_accepted_because_only_the_gate_may_call_a_failure_flaky(tmp_path):
    tree = tmp_path / "wt"
    tree.mkdir()
    repo = _evidence(tmp_path, "111", {"verdict": "flaky", "root": str(tree)})
    assert merge_to_main.gate_verdict(repo, "111", tree)["verdict"] == "flaky"


@pytest.mark.parametrize("verdict", ["red", "timeout", "started", "unfinished"])
def test_a_stamp_that_is_not_green_takes_no_lease(tmp_path, verdict):
    tree = tmp_path / "wt"
    tree.mkdir()
    repo = _evidence(tmp_path, "111", {"verdict": verdict, "root": str(tree)})
    with pytest.raises(merge_to_main.MergeRefused, match="not green"):
        merge_to_main.gate_verdict(repo, "111", tree)


def test_a_green_stamp_from_a_different_tree_is_refused(tmp_path):
    """A stamp covers BYTES. A sibling campaign's green verdict says nothing about this
    candidate, and accepting it would merge untested code with a verdict attached."""
    tree, other = tmp_path / "wt", tmp_path / "elsewhere"
    tree.mkdir()
    other.mkdir()
    repo = _evidence(tmp_path, "111", {"verdict": "green", "root": str(other)})
    with pytest.raises(merge_to_main.MergeRefused, match="ran over"):
        merge_to_main.gate_verdict(repo, "111", tree)


def test_a_stamp_with_no_recorded_result_is_refused(tmp_path):
    with pytest.raises(merge_to_main.MergeRefused, match="no recorded result"):
        merge_to_main.gate_verdict(tmp_path, "nosuch", tmp_path)


# ---- the CLI's own contract --------------------------------------------------------------

def test_merge_without_a_gate_stamp_is_a_usage_error():
    proc = subprocess.run([str(MERGE), "merge", "--branch", "audit/x"],
                          capture_output=True, text=True, check=False, timeout=60)
    assert proc.returncode == 2
    assert "--gate-stamp" in proc.stderr


def test_a_refusal_prints_its_reason_and_exits_one_rather_than_raising(tmp_path):
    proc = subprocess.run([str(MERGE), "merge", "--repo", str(tmp_path), "--branch", "audit/x",
                           "--gate-stamp", "nosuch"],
                          capture_output=True, text=True, check=False, timeout=60)
    assert proc.returncode == 1
    assert "merge-to-main:" in proc.stderr
    assert "nosuch" in proc.stderr


# ---- WHICH checkout is the main one -------------------------------------------------------
#
# The script lives in `deploy/`, so a candidate's worktree holds a copy and that copy is what a
# run calls. Resolved from the script's own location, the next version would come from the
# candidate's CHANGELOG, the gate evidence would be looked for where only the main checkout has
# it, and the fast-forward would run in the tree that already holds the branch. These hold the
# resolution from both ends.

GATE_SCRIPT = "# the gate this repository ships\n"


def _repo_with_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """A real repository with a `main` branch and one worktree on a branch of its own."""
    repo = tmp_path / "repo"
    repo.mkdir()
    run = lambda *args, cwd=repo: subprocess.run(  # noqa: E731 — one local shorthand
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True, timeout=60)
    run("init", "--quiet", "--initial-branch=main")
    run("config", "user.email", "t@t")
    run("config", "user.name", "t")
    (repo / "CHANGELOG.md").write_text(_changelog("0.587.0", "0.586.0"), encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src/rsched").mkdir()
    (repo / "src/rsched/__init__.py").write_text('__version__ = "0.587.0"\n', encoding="utf-8")
    (repo / "src/rsched/core.py").write_text("x = 0\n", encoding="utf-8")
    (repo / "deploy/gate").mkdir(parents=True)
    (repo / "deploy/gate/candidate_gate.py").write_text(GATE_SCRIPT, encoding="utf-8")
    run("add", "-A")
    run("commit", "--quiet", "-m", "main at 0.587.0")
    tree = repo / ".audit-wt" / "cand"
    run("worktree", "add", "--quiet", "-b", "audit/cand", str(tree))
    return repo, tree


def test_the_main_checkout_is_found_from_inside_a_worktree_not_assumed_to_be_the_cwd(tmp_path):
    repo, tree = _repo_with_worktree(tmp_path)
    assert merge_to_main.main_worktree(tree).resolve() == repo.resolve()
    assert merge_to_main.main_worktree(repo).resolve() == repo.resolve()


def test_the_next_version_comes_from_mains_ref_even_when_the_candidate_renumbered_itself(tmp_path):
    """The whole point: a candidate that wrote 0.588.0 into its own CHANGELOG must still be
    numbered against what MAIN shipped (0.587.0), not against its own file."""
    repo, tree = _repo_with_worktree(tmp_path)
    (tree / "CHANGELOG.md").write_text(_changelog("0.588.0", "0.587.0"), encoding="utf-8")
    assert merge_to_main.next_version(merge_to_main.main_changelog(repo)) == "0.588.0"
    assert merge_to_main.next_version(merge_to_main.main_changelog(tree)) == "0.588.0"


def test_a_dirty_main_checkout_does_not_change_the_number_either(tmp_path):
    """`main`'s CHANGELOG is read out of the REF: a session mid-release has already edited the
    file in the main checkout, and that edit is not something main has shipped."""
    repo, _tree = _repo_with_worktree(tmp_path)
    (repo / "CHANGELOG.md").write_text(_changelog("0.599.0", "0.587.0"), encoding="utf-8")
    assert merge_to_main.next_version(merge_to_main.main_changelog(repo)) == "0.588.0"


def test_merging_into_the_tree_that_holds_the_candidate_is_refused(tmp_path):
    repo, _tree = _repo_with_worktree(tmp_path)
    _evidence(repo, "111", {"verdict": "green", "root": str(repo)})
    with pytest.raises(merge_to_main.MergeRefused, match="same directory"):
        merge_to_main.merge(repo, repo, "audit/cand", "111")


def test_a_main_checkout_on_another_branch_is_refused(tmp_path):
    """A fast-forward lands on whatever HEAD is: a main checkout parked on another branch would
    take the candidate there instead, and the push would report success."""
    repo, tree = _repo_with_worktree(tmp_path)
    _evidence(repo, "111", {"verdict": "green", "root": str(tree)})
    subprocess.run(["git", "-C", str(repo), "checkout", "--quiet", "-b", "parked"],
                   capture_output=True, text=True, check=True, timeout=60)
    with pytest.raises(merge_to_main.MergeRefused, match="not main"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")


# ---- the stamp must IDENTIFY and COVER the bytes it merges ------------------------------

def _covering(repo: Path, branch: str, stages: tuple[str, ...] = ("quality", "fast", "ui"),
              **over) -> dict:
    """A summary of the shape the repo's own gate records: green, clean, naming the branch head
    as the gated commit, the stages that actually ran and the gate script that judged it."""
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", branch], capture_output=True,
                          text=True, check=True, timeout=60).stdout.strip()
    script = {"path": str(repo / "deploy/gate/candidate_gate.py"),
              "sha256": hashlib.sha256(GATE_SCRIPT.encode()).hexdigest()}
    return {"verdict": "green", "mode": "release", "dirty": [], "commit": head,
            "stages_run": list(stages), "gate_script": script, **over}


def test_a_stamp_over_a_dirty_tree_is_refused(tmp_path):
    repo, _tree = _repo_with_worktree(tmp_path)
    summary = _covering(repo, "audit/cand", dirty=["src/rsched/x.py"])
    with pytest.raises(merge_to_main.MergeRefused, match="not clean"):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")


def test_a_stamp_recording_no_commit_is_refused_with_the_remedy_named(tmp_path):
    """Only the repo's own gate records the gated head, so a stamp from a stale private copy
    is refused with the re-gate named rather than guessed green on a path match."""
    repo, _tree = _repo_with_worktree(tmp_path)
    summary = _covering(repo, "audit/cand")
    summary.pop("commit")
    with pytest.raises(merge_to_main.MergeRefused, match="records no commit"):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")
    gone = _covering(repo, "audit/cand")
    gone.pop("dirty")
    with pytest.raises(merge_to_main.MergeRefused, match="records no dirty list"):
        merge_to_main.stamp_covers(repo, gone, "audit/cand", "111")


def test_a_stamp_covering_the_branch_head_is_accepted(tmp_path):
    repo, _tree = _repo_with_worktree(tmp_path)
    out = merge_to_main.stamp_covers(repo, _covering(repo, "audit/cand"), "audit/cand", "111")
    assert out["commits_since"] == "none" and out["owed_stages"] == []


def test_prose_commits_after_the_gated_head_do_not_void_the_stamp(tmp_path):
    """Free prose can change no test outcome — that is `classify`'s own partition — so a note
    added after the gate ran does not force a re-gate."""
    repo, tree = _repo_with_worktree(tmp_path)
    summary = _covering(repo, "audit/cand")
    (tree / "NOTES.md").write_text("words\n", encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "commit", "--quiet", "-m", "prose only")
    out = merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")
    assert out["commits_since"] == "prose"


def test_source_commits_after_the_gated_head_void_the_stamp(tmp_path):
    repo, tree = _repo_with_worktree(tmp_path)
    summary = _covering(repo, "audit/cand")
    (tree / "src/rsched/late.py").write_text("x = 1\n", encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "commit", "--quiet", "-m", "a late source edit")
    with pytest.raises(merge_to_main.MergeRefused, match="files since are source"):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")


def test_a_stamp_that_ran_only_quality_cannot_qualify_a_source_merge(tmp_path):
    """A `quality` stamp runs no test at all, in about ten seconds, so it answers for nothing a
    source change can break."""
    repo, tree = _repo_with_worktree(tmp_path)
    (tree / "src/rsched/feature.py").write_text("x = 1\n", encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "commit", "--quiet", "-m", "a source candidate")
    summary = _covering(repo, "audit/cand", stages=("quality",))
    with pytest.raises(merge_to_main.MergeRefused, match="never ran"):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")


def test_a_release_resumed_from_ui_does_not_qualify_a_source_merge(tmp_path):
    """`release --from ui` records mode `release` while only the browser stage ran, so the WORD
    cannot be the test: what the verdict says it RAN is."""
    repo, tree = _repo_with_worktree(tmp_path)
    (tree / "src/rsched/feature.py").write_text("x = 1\n", encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "commit", "--quiet", "-m", "a source candidate")
    summary = _covering(repo, "audit/cand", stages=("ui",))
    with pytest.raises(merge_to_main.MergeRefused, match=r"\['quality', 'fast'\] never ran"):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")


def test_a_whole_release_stamp_qualifies_every_delta_class(tmp_path):
    repo, tree = _repo_with_worktree(tmp_path)
    (tree / "src/rsched/feature.py").write_text("x = 1\n", encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "commit", "--quiet", "-m", "a source candidate")
    out = merge_to_main.stamp_covers(repo, _covering(repo, "audit/cand"), "audit/cand", "111")
    assert out["owed_stages"] == ["quality", "fast", "ui"]
    assert out["stages_run"] == ["fast", "quality", "ui"]


def test_an_unreadable_git_status_is_unknown_and_never_clean(tmp_path):
    """The gate records `dirty: null` when git could not answer. A merge that read that as
    clean would clear a candidate on the one reading that proves nothing."""
    repo, _tree = _repo_with_worktree(tmp_path)
    summary = _covering(repo, "audit/cand", dirty=None)
    with pytest.raises(merge_to_main.MergeRefused, match="unknown is not clean"):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")


def test_a_stamp_that_does_not_say_which_stages_it_ran_is_refused(tmp_path):
    repo, _tree = _repo_with_worktree(tmp_path)
    summary = _covering(repo, "audit/cand")
    summary.pop("stages_run")
    with pytest.raises(merge_to_main.MergeRefused, match="does not say which stages"):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")


def test_a_torn_result_file_is_a_refusal_rather_than_a_crash(tmp_path):
    """The gate writes its result last, so a truncated one means it died writing it — the
    caller must be told to re-gate, not handed a JSONDecodeError."""
    tree = tmp_path / "wt"
    tree.mkdir()
    evidence = tmp_path / ".audit-wt" / ".gate-evidence"
    evidence.mkdir(parents=True)
    (evidence / "111.result.json").write_text('{"verdict": "gre', encoding="utf-8")
    with pytest.raises(merge_to_main.MergeRefused, match="not readable JSON"):
        merge_to_main.gate_verdict(tmp_path, "111", tree)


@pytest.mark.parametrize("name", [
    "docs/prompt-anatomy.md",             # held byte-for-byte against the projection
    "docs/designs.md",                    # its headings are read as orders
    "docs/run-gates.md",                  # quoted by the run-gate tests
    "docs/testing.md",                    # every guide's claims are checked against the source
    "docs/architecture.md",               # the same corpus-wide check
    "library-seed/rules/honesty.md",      # the seeded library the product loads
    "static/fonts/OFL-mono.txt",          # a served asset
    "CLAUDE.md",                          # held to a line cap
    "CHANGELOG.md",                       # held to the header grammar and the one version
])
def test_prose_the_suite_reads_as_data_is_not_a_free_delta(name):
    """"Prose can change no test outcome" is false for every document a test opens, and the
    suite reads whole directories of them — so prose inside a directory is classed with the
    code beside it, and only a root document under no contract is free."""
    assert merge_to_main.classify([name]).kind == "source"


# ---- a whole merge, against a repository with an origin to push to ----------------------

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                          check=True, timeout=60).stdout.strip()


def _commit(cwd: Path, files: dict[str, str], message: str) -> str:
    """Write `files` (path → text) in `cwd`, commit them, and return the new head."""
    for name, text in files.items():
        (cwd / name).parent.mkdir(parents=True, exist_ok=True)
        (cwd / name).write_text(text, encoding="utf-8")
    _git(cwd, "add", "--", *files)
    _git(cwd, "commit", "--quiet", "-m", message)
    return _git(cwd, "rev-parse", "HEAD")


def _release(version: str, *below: str) -> dict[str, str]:
    """The two files of a candidate's own release: its CHANGELOG entry on top of the releases
    main shipped, and the version it declares."""
    return {"CHANGELOG.md": _changelog(version, *(below or ("0.587.0", "0.586.0"))),
            "src/rsched/__init__.py": f'__version__ = "{version}"\n'}


def _with_origin(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """A repo whose `main` is pushed to a local bare origin, a candidate worktree, and a merge
    lease of this test's own."""
    monkeypatch.setattr(merge_to_main, "LEASE", tmp_path / "merge.lock")
    repo, tree = _repo_with_worktree(tmp_path)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", "--initial-branch=main", str(origin))
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "--quiet", "origin", "main")
    return repo, tree


def _pushed_from_elsewhere(tmp_path: Path) -> None:
    """Move the origin's `main` from a second clone, so the local one is behind it."""
    other = tmp_path / "elsewhere"
    _git(tmp_path, "clone", "--quiet", str(tmp_path / "origin.git"), str(other))
    _git(other, "config", "user.email", "t@t")
    _git(other, "config", "user.name", "t")
    _commit(other, {"NOTES.md": "pushed from elsewhere\n"}, "origin moved")
    _git(other, "push", "--quiet", "origin", "main")


def _landable(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """A repo with an origin and a committed candidate — everything a real merge needs: a
    source change and ONE release of its own, numbered 0.590.0 so the merge has to move it."""
    repo, tree = _with_origin(tmp_path, monkeypatch)
    _commit(tree, {"src/rsched/feature.py": "x = 1\n", **_release("0.590.0")}, "the candidate")
    return repo, tree


def _stamped(repo: Path, tree: Path, stamp: str = "111", **over) -> str:
    """Record a green release stamp covering the candidate's head, and return its id."""
    _evidence(repo, stamp, {**_covering(repo, "audit/cand"), "root": str(tree), **over})
    return stamp


@pytest.mark.parametrize(("field", "value", "match"), [
    ("dirty", ["src/rsched/x.py"], "not clean"),
    ("dirty", None, "unknown is not clean"),
    ("commit", None, "records no commit"),
    ("stages_run", ["ui"], "never ran"),
    ("gate_script", None, "records no gate script hash"),
    ("gate_script", {"path": "/private/copy/candidate_gate.py", "sha256": "0" * 64},
     "not the gate script main holds"),
])
def test_merge_itself_refuses_a_stamp_that_does_not_cover_the_candidate(
        tmp_path, monkeypatch, field, value, match):
    """THROUGH `merge`, not through `stamp_covers` alone: a pin that only calls the checker
    stays green when the CALL is deleted, which is exactly how a guard stops guarding. Each
    case leaves main unmoved, which is the property that matters."""
    repo, tree = _landable(tmp_path, monkeypatch)
    before = _git(repo, "rev-parse", "main")
    _evidence(repo, "111", {**_covering(repo, "audit/cand"), "root": str(tree), field: value})
    with pytest.raises(merge_to_main.MergeRefused, match=match):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _git(repo, "rev-parse", "main") == before, "main moved on a refused merge"


def test_merge_itself_refuses_when_main_gained_source_this_candidate_never_gated(
        tmp_path, monkeypatch):
    """The other refusal the merge owes, pinned the same way: a source file main gained under
    the candidate is not answered by a gate that ran before it existed."""
    repo, tree = _landable(tmp_path, monkeypatch)
    (repo / "src/rsched/other.py").write_text("y = 2\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", "main moved under the candidate")
    before = _git(repo, "rev-parse", "main")
    _evidence(repo, "111", {**_covering(repo, "audit/cand"), "root": str(tree)})
    with pytest.raises(merge_to_main.MergeRefused, match="main gained source"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _git(repo, "rev-parse", "main") == before, "main moved on a refused merge"


def test_a_refusal_over_what_main_gained_names_a_remedy_the_caller_can_reach(tmp_path,
                                                                            monkeypatch):
    """A stamp describes ONE tree, and the stages it ran all ran before main gained anything —
    so no stamp of this candidate answers for those files, whatever tier it is. The refusal has
    to name the way through (rebase, re-gate, merge with that stamp) rather than a tiered answer
    that would need a second stamp this script does not take."""
    repo, tree = _landable(tmp_path, monkeypatch)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests/test_new_leaf.py").write_text("def test_x():\n    assert True\n",
                                                 encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", "main gained a leaf test module")
    before = _git(repo, "rev-parse", "main")
    _evidence(repo, "111", {**_covering(repo, "audit/cand"), "root": str(tree)})
    with pytest.raises(merge_to_main.MergeRefused, match="Rebase onto main, re-gate"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _git(repo, "rev-parse", "main") == before


def test_a_retry_after_a_failed_push_lands_with_the_same_stamp(tmp_path, monkeypatch):
    """A push that failed leaves the merge's OWN renumber commit after the gated head, and that
    commit touches the version and the CHANGELOG — source, by every other reading. The retry
    must land: the commit carries this stamp in its trailer, so it is this gate's own work."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _evidence(repo, "111", {**_covering(repo, "audit/cand"), "root": str(tree)})
    # The renumber commit the first attempt made, reproduced exactly: same paths, same trailer.
    (tree / "src/rsched/__init__.py").write_text('__version__ = "0.588.0"\n', encoding="utf-8")
    _git(tree, "add", "--", "src/rsched/__init__.py")
    _git(tree, "commit", "--quiet", "-m",
         "The merge assigns this candidate 0.588.0\n\nMerge-gate-stamp: 111\n")
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert out["commit"] == out["origin"]


def test_a_commit_that_is_not_this_merges_own_still_voids_the_stamp(tmp_path, monkeypatch):
    """The retry allowance is keyed on THIS stamp's trailer, so a hand-made version bump — the
    same two files, no trailer — is still ungated bytes."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _evidence(repo, "111", {**_covering(repo, "audit/cand"), "root": str(tree)})
    (tree / "src/rsched/__init__.py").write_text('__version__ = "0.599.0"\n', encoding="utf-8")
    _git(tree, "add", "--", "src/rsched/__init__.py")
    _git(tree, "commit", "--quiet", "-m", "a hand bump nobody gated")
    with pytest.raises(merge_to_main.MergeRefused, match="files since are source"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")


@pytest.mark.parametrize(("written", "subject"), [
    ("0.590.0", "The merge assigns this candidate 0.588.0"),
    ("0.588.0", "The merge records the gate of this candidate, already 0.588.0"),
])
def test_a_merge_lands_whether_or_not_the_number_has_to_move(tmp_path, monkeypatch, written, subject):
    """A candidate that already carries the number the merge assigns changes no byte when it is
    renumbered, and the merge commit that records its gate stamp must still be made — git refused
    it as empty, after the rebase and before the fast-forward, so the release stopped half-landed."""
    monkeypatch.setattr(merge_to_main, "LEASE", tmp_path / "merge.lock")
    repo, tree = _repo_with_worktree(tmp_path)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", str(origin))
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "--quiet", "origin", "main")
    today = merge_to_main.time.strftime("%Y-%m-%d")
    (tree / "CHANGELOG.md").write_text(
        _changelog("0.587.0", "0.586.0").replace("# Changelog\n\n",
                                                f"# Changelog\n\n## [{written}] — {today}\n\n- new\n\n"),
        encoding="utf-8")
    (tree / "src/rsched/__init__.py").write_text(f'__version__ = "{written}"\n', encoding="utf-8")
    _git(tree, "commit", "--quiet", "-am", "the candidate")
    _evidence(repo, "111", {**_covering(repo, "audit/cand"), "root": str(tree)})

    out = merge_to_main.merge(repo, tree, "audit/cand", "111")

    assert out["version"] == "0.588.0" and out["commit"] == out["origin"]
    assert _git(repo, "log", "-1", "--format=%s", "main") == subject
    assert "Merge-gate-stamp: 111" in _git(repo, "log", "-1", "--format=%b", "main")
    assert '"0.588.0"' in (repo / "src/rsched/__init__.py").read_text(encoding="utf-8")


# ---- what the stamp must have RUN, and which gate wrote it --------------------------------

@pytest.mark.parametrize(("module", "stages", "missing"), [
    ("tests/test_new.py", ("quality",), r"\['fast'\] never ran"),
    ("tests/ui/test_new.py", ("quality", "fast"), r"\['ui'\] never ran"),
])
def test_a_candidate_that_only_adds_a_test_module_does_not_land_on_a_stamp_that_never_ran_it(
        tmp_path, monkeypatch, module, stages, missing):
    """A quality stamp runs no test, so a candidate adding a failing test module would land on
    it. The stamp must have run the stage that runs the module."""
    repo, tree = _with_origin(tmp_path, monkeypatch)
    _commit(tree, {module: "def test_x():\n    assert False\n"}, "a test-only candidate")
    before = _git(repo, "rev-parse", "main")
    _stamped(repo, tree, stages_run=list(stages))
    with pytest.raises(merge_to_main.MergeRefused, match=missing):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _git(repo, "rev-parse", "main") == before


def test_a_source_file_renamed_into_prose_still_owes_what_source_owes(tmp_path, monkeypatch):
    """A rename is a deletion under the old name. Read with rename detection the candidate's
    delta is one prose file, and it lands with no stage run."""
    repo, tree = _with_origin(tmp_path, monkeypatch)
    _git(tree, "mv", "src/rsched/core.py", "NOTES.md")
    _git(tree, "commit", "--quiet", "-m", "source renamed into a note")
    _stamped(repo, tree, stages_run=[])
    with pytest.raises(merge_to_main.MergeRefused, match="delta is source"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")


# ---- what main gained under the candidate --------------------------------------------------

def test_a_file_both_sides_changed_is_part_of_what_main_gained(tmp_path, monkeypatch):
    """The candidate's stamp judged ITS version of a file, never main's change to the same
    one — so a file both sides touched is in the delta, through `plan` and `merge` alike."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _commit(repo, {"src/rsched/feature.py": "x = 2\n"}, "main changed the same file")
    _stamped(repo, tree)
    delta = merge_to_main.plan(repo, tree, "audit/cand")["delta"]
    assert (delta["kind"], delta["files"]) == ("source", ["src/rsched/feature.py"])
    with pytest.raises(merge_to_main.MergeRefused, match="main gained source"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")


def test_documentation_main_gained_is_not_free_but_a_root_note_is(tmp_path, monkeypatch):
    """The suite reads `docs/` as data, so a page main gained owes the candidate a re-gate; a
    note at the repository root is read by no test, and the candidate lands over it."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _commit(repo, {"docs/guide.md": "a page the suite reads\n"}, "main gained a docs page")
    _stamped(repo, tree)
    with pytest.raises(merge_to_main.MergeRefused, match="main gained source"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    _git(repo, "reset", "--quiet", "--hard", "HEAD~1")
    _commit(repo, {"NOTES.txt": "a note no test reads\n"}, "main gained a root note")
    landed = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert (landed["delta"]["kind"], landed["version"]) == ("prose", "0.588.0")
    assert (repo / "src/rsched/feature.py").exists()


def test_a_source_file_main_renamed_into_prose_is_a_source_change(tmp_path, monkeypatch):
    repo, tree = _landable(tmp_path, monkeypatch)
    _git(repo, "mv", "src/rsched/core.py", "NOTES.md")
    _git(repo, "commit", "--quiet", "-m", "main renamed source into a note")
    delta = merge_to_main.plan(repo, tree, "audit/cand")["delta"]
    assert delta["kind"] == "source"
    assert delta["files"] == ["NOTES.md", "src/rsched/core.py"]


def test_plan_reads_and_writes_nothing(tmp_path, monkeypatch):
    """`plan` answers from the refs and objects the repository already holds: it fetches
    nothing, takes no lease and leaves both trees and every ref exactly as they were."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _pushed_from_elsewhere(tmp_path)

    def state() -> tuple[str, ...]:
        return (_git(repo, "for-each-ref"), _git(repo, "status", "--porcelain"),
                _git(tree, "status", "--porcelain"),
                str(sorted(p.name for p in (repo / ".git").iterdir())))

    before = state()
    out = merge_to_main.plan(repo, tree, "audit/cand")
    assert out["version"] == "0.588.0" and out["delta"]["kind"] == "prose"
    assert state() == before
    assert not (tmp_path / "merge.lock").exists()


def test_a_dry_run_changes_nothing(tmp_path, monkeypatch):
    """`--dry-run` runs the checks and stops: no rebase of the candidate, no lease, no fetch."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _commit(repo, {"NOTES.md": "words\n"}, "main gained a note")
    heads = (_git(repo, "rev-parse", "main"), _git(repo, "rev-parse", "audit/cand"))
    out = merge_to_main.merge(repo, tree, "audit/cand", "111", dry_run=True)
    assert out["dry_run"] is True and out["version"] == "0.588.0"
    assert (_git(repo, "rev-parse", "main"), _git(repo, "rev-parse", "audit/cand")) == heads
    assert not (tmp_path / "merge.lock").exists()


def test_main_moving_while_the_merge_waits_for_the_lease_is_seen(tmp_path, monkeypatch):
    """Every check that reads main runs again once the lease is held: a source change main
    gained during the wait is not landed on a stamp that never saw it."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    real = merge_to_main.leased

    @contextlib.contextmanager
    def after_a_wait():
        _commit(repo, {"src/rsched/other.py": "y = 2\n"}, "main moved during the wait")
        _git(repo, "push", "--quiet", "origin", "main")
        with real():
            yield

    monkeypatch.setattr(merge_to_main, "leased", after_a_wait)
    with pytest.raises(merge_to_main.MergeRefused, match="main gained source"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _git(repo, "log", "-1", "--format=%s", "main") == "main moved during the wait"
    assert "the candidate" in _git(tree, "log", "-1", "--format=%s")


# ---- a merge that fails leaves both branches where it found them ---------------------------

def test_a_rebase_conflict_is_aborted_and_the_tree_is_as_it_was(tmp_path, monkeypatch):
    repo, tree = _with_origin(tmp_path, monkeypatch)
    _commit(tree, {"NOTES.md": "the candidate's words\n", "src/rsched/feature.py": "x = 1\n",
                   **_release("0.590.0")}, "the candidate")
    _stamped(repo, tree)
    head = _git(tree, "rev-parse", "HEAD")
    _commit(repo, {"NOTES.md": "main's words\n"}, "main wrote the same note")
    _git(repo, "push", "--quiet", "origin", "main")
    for _attempt in range(2):
        with pytest.raises(merge_to_main.MergeRefused, match="The rebase was aborted"):
            merge_to_main.merge(repo, tree, "audit/cand", "111")
        assert _git(tree, "rev-parse", "HEAD") == head
        assert _git(tree, "status", "--porcelain") == ""
        assert not Path(_git(tree, "rev-parse", "--path-format=absolute", "--git-path",
                             "rebase-merge")).exists()


def test_a_failed_push_puts_main_back_and_the_retry_lands_the_same_number(tmp_path, monkeypatch):
    """A push the origin rejects must not leave local main ahead: the retry would read the
    candidate's own number as shipped and land the one above it. Both branches go back, and
    the same stamp then lands the number the first attempt was assigned."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    heads = (_git(repo, "rev-parse", "main"), _git(repo, "rev-parse", "audit/cand"))
    hook = tmp_path / "origin.git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho refused by the origin >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    with pytest.raises(merge_to_main.MergeRefused, match="nothing landed"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")

    assert (_git(repo, "rev-parse", "main"), _git(repo, "rev-parse", "audit/cand")) == heads
    assert _git(repo, "rev-parse", "origin/main") == heads[0]
    assert _git(tree, "status", "--porcelain") == ""
    assert '"0.587.0"' in (repo / "src/rsched/__init__.py").read_text(encoding="utf-8")

    hook.unlink()
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")

    assert out["version"] == "0.588.0" and out["commit"] == out["origin"]
    log = _git(repo, "show", "main:CHANGELOG.md")
    assert [f"{a}.{b}.{c}" for a, b, c, _ in merge_to_main.HEADER.findall(log)] == [
        "0.588.0", "0.587.0", "0.586.0"]


def test_a_failed_push_undoes_the_rebase_too(tmp_path, monkeypatch):
    """The candidate goes back to the commit it came with, not to its rebased head."""
    repo, tree = _candidate_to_rebase(tmp_path, monkeypatch)
    before = _where(repo, tree)
    _script(tmp_path / "origin.git/hooks/pre-receive", "exit 1")
    with pytest.raises(merge_to_main.MergeRefused, match="nothing landed"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _where(repo, tree) == before


def test_a_push_that_arrived_before_its_connection_dropped_has_landed(tmp_path, monkeypatch):
    """Git reports a failure the origin does not share. Putting main back would leave it behind
    the release it shipped, so the origin's answer decides."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    real = merge_to_main.git

    def dropped(where: Path, *args: str, check: bool = True) -> str:
        out = real(where, *args, check=check)
        if args[0] == "push":
            # The tracking ref is not updated either when the answer never came back.
            real(where, "update-ref", "refs/remotes/origin/main", "main~2")
            raise merge_to_main.MergeRefused("git push failed: the remote end hung up")
        return out

    monkeypatch.setattr(merge_to_main, "git", dropped)
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert out["version"] == "0.588.0"
    assert out["commit"] == out["origin"] == _git(repo, "rev-parse", "main")
    assert _git(tmp_path / "origin.git", "rev-parse", "main") == out["commit"]


def test_a_candidate_local_main_already_holds_is_recognised_not_renumbered(tmp_path,
                                                                          monkeypatch):
    """An attempt that died between the fast-forward and the push leaves the candidate inside
    local main. Merging it again would number it above itself; it is named instead."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _git(repo, "merge", "--quiet", "--ff-only", "audit/cand")
    held = _git(repo, "rev-parse", "main")
    with pytest.raises(merge_to_main.MergeRefused, match="main already holds audit/cand"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _git(repo, "rev-parse", "main") == held


def test_an_origin_ahead_of_local_main_is_refused_before_anything_moves(tmp_path, monkeypatch):
    """With origin ahead, the number would be read from a main that is not the newest and the
    push would be rejected on every retry — so it is refused up front, with the way through."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _pushed_from_elsewhere(tmp_path)
    heads = (_git(repo, "rev-parse", "main"), _git(repo, "rev-parse", "audit/cand"))
    with pytest.raises(merge_to_main.MergeRefused, match="holds commits local main"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert (_git(repo, "rev-parse", "main"), _git(repo, "rev-parse", "audit/cand")) == heads


def test_a_tree_holding_another_branch_is_refused(tmp_path, monkeypatch):
    """The rebase and the numbering commit go to whatever the tree has checked out; on another
    branch the named one would be fast-forwarded without its number."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _git(tree, "checkout", "--quiet", "-b", "audit/elsewhere")
    with pytest.raises(merge_to_main.MergeRefused, match="not audit/cand"):
        merge_to_main.merge(repo, tree, "audit/cand", "111")


# ---- the number a release lands as ---------------------------------------------------------

def test_a_merge_lands_through_the_command_line(tmp_path, monkeypatch, capsys):
    """The call shape the callers use: exit 0, the assigned number in the JSON, and the
    one-line answer when JSON was not asked for."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    argv = ["--repo", str(repo), "--tree", str(tree), "--branch", "audit/cand"]
    assert merge_to_main.main(["plan", *argv]) == 0
    assert capsys.readouterr().out.startswith("plan: 0.588.0 · delta prose · owes nothing")
    assert merge_to_main.main(["merge", *argv, "--gate-stamp", "111", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["version"], out["served_version"], out["gate_stamp"]) == (
        "0.588.0", "0.588.0", "111")
    assert out["commit"] == out["origin"] == _git(repo, "rev-parse", "main")
    assert merge_to_main.main(["merge", *argv, "--gate-stamp", "nosuch"]) == 1


def test_a_candidate_opening_the_next_major_keeps_its_number(tmp_path, monkeypatch):
    """A major is a decision the candidate carries: `1.0.0` over a shipped `0.587.0`, in its
    one new header and its `__version__` alike, lands as 1.0.0 — never as the next minor."""
    repo, tree = _with_origin(tmp_path, monkeypatch)
    _commit(tree, {"src/rsched/feature.py": "x = 1\n", **_release("1.0.0")}, "the 1.0 candidate")
    _stamped(repo, tree)
    assert merge_to_main.plan(repo, tree, "audit/cand")["version"] == "1.0.0"

    out = merge_to_main.merge(repo, tree, "audit/cand", "111")

    today = merge_to_main.time.strftime("%Y-%m-%d")
    assert out["version"] == out["served_version"] == "1.0.0"
    assert _git(repo, "show", "main:CHANGELOG.md").splitlines()[2] == f"## [1.0.0] — {today}"
    assert _git(repo, "log", "-1", "--format=%s", "main") == (
        "The merge records the gate of this candidate, already 1.0.0")
    assert "Merge-gate-stamp: 111" in _git(repo, "log", "-1", "--format=%b", "main")


@pytest.mark.parametrize(("files", "match"), [
    ({"src/rsched/feature.py": "x = 1\n"}, "adds no release header of its own"),
    ({"CHANGELOG.md": _changelog("0.589.0", "0.588.0", "0.587.0", "0.586.0"),
      "src/rsched/__init__.py": '__version__ = "0.589.0"\n'}, "adds 2 release headers"),
    ({"CHANGELOG.md": _changelog("0.588.0", "0.587.1", "0.586.0"),
      "src/rsched/__init__.py": '__version__ = "0.588.0"\n'}, "changed the releases below"),
    ({"CHANGELOG.md": _changelog("2.0.0", "0.587.0", "0.586.0"),
      "src/rsched/__init__.py": '__version__ = "2.0.0"\n'}, "the one major a merge keeps is 1.0.0"),
    ({"CHANGELOG.md": _changelog("1.0.0", "0.587.0", "0.586.0"),
      "src/rsched/__init__.py": '__version__ = "0.588.0"\n'}, "carried by both"),
])
def test_a_candidate_that_is_not_exactly_one_release_is_refused(tmp_path, monkeypatch, files,
                                                               match):
    """With no header of its own the merge would renumber a release main shipped; with two it
    would ship one number twice; and a major is kept only as the next one, carried by the
    header and the version together. Each leaves main unmoved."""
    repo, tree = _with_origin(tmp_path, monkeypatch)
    _commit(tree, files, "the candidate")
    _stamped(repo, tree)
    before = _git(repo, "rev-parse", "main")
    with pytest.raises(merge_to_main.MergeRefused, match=match):
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _git(repo, "rev-parse", "main") == before


def test_the_release_after_a_major_is_its_next_minor():
    assert merge_to_main.next_version(_changelog("1.0.0", "0.786.0")) == "1.1.0"
    shipped = _changelog("1.0.0", "0.786.0")
    assert merge_to_main.landing_version(
        shipped, shipped, _changelog("0.787.0", "1.0.0", "0.786.0"),
        '__version__ = "0.787.0"\n') == "1.1.0"


#: A `git` that never answers and records the signal that ended it. SIGKILL leaves no record.
HANGING_GIT = """#!/bin/sh
trap 'echo TERM >> "$GIT_SIGNALS"; exit 143' TERM
sleep 30 &
wait
"""


def test_a_git_call_out_of_time_is_terminated_never_killed_outright(tmp_path, monkeypatch):
    """Git removes its lock files on SIGTERM and cannot on SIGKILL, so a call that outlives its
    clock is ended by the first and the merge refuses, naming the call."""
    repo, tree = _repo_with_worktree(tmp_path)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text(HANGING_GIT, encoding="utf-8")
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GIT_SIGNALS", str(tmp_path / "signals"))
    monkeypatch.setattr(merge_to_main, "GIT_TIMEOUT_S", 0.3)
    with pytest.raises(merge_to_main.MergeRefused, match="did not finish in"):
        merge_to_main.plan(repo, tree, "audit/cand")
    assert (tmp_path / "signals").read_text(encoding="utf-8") == "TERM\n"


# ---- a merge ended by a signal --------------------------------------------------------------
#
# Each runs the CLI in a process of its own, because the signal has to reach the tool and not
# pytest. What sends it is a stand-in `git` or a hook, from inside the step under test, so no
# test guesses at a moment with a sleep.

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
#: the lease was still held.
SIGNAL_AND_HANG = """
trap 'sleep 0.4; flock -n "$LEASE" true && echo free >> "$SEEN" || echo held >> "$SEEN"; exit 1' TERM
kill -TERM "$TOOL"
sleep 20 &
wait
"""


def _script(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def _standin_git(tmp_path: Path, body: str) -> None:
    """A `git` that runs `body` first, with the call's verb in `$verb`, then the real git."""
    _script(tmp_path / "bin/git", f'verb=$3\n{body}\nexec "$REAL" "$@"')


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


def _where(repo: Path, tree: Path) -> tuple[str, ...]:
    """Everything a put-back restores: both branches, what the tree has checked out, and that
    neither checkout holds a half-made change."""
    return (_git(repo, "rev-parse", "main"), _git(repo, "rev-parse", "audit/cand"),
            _git(tree, "rev-parse", "--abbrev-ref", "HEAD"), _git(tree, "status", "--porcelain"),
            _git(repo, "status", "--porcelain", "--untracked-files=no"))


def _candidate_to_rebase(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """A stamped candidate under which main gained a note, so the rebase has work to do."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _commit(repo, {"NOTES.txt": "a note no test reads\n"}, "main gained a root note")
    _git(repo, "push", "--quiet", "origin", "main")
    return repo, tree


def _lands_now(tmp_path: Path, repo: Path, tree: Path) -> None:
    """The promise in the exit line: the same stamp merges once nothing is in the way."""
    shutil.rmtree(tmp_path / "bin", ignore_errors=True)
    shutil.rmtree(repo / ".git/hooks", ignore_errors=True)
    shutil.rmtree(tmp_path / "origin.git/hooks", ignore_errors=True)
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert out["version"] == "0.588.0" and out["commit"] == out["origin"]


def test_a_signal_during_the_rebase_puts_the_candidate_back(tmp_path, monkeypatch):
    """The hook hangs with the rebase half done and the tree's HEAD detached."""
    repo, tree = _candidate_to_rebase(tmp_path, monkeypatch)
    before = _where(repo, tree)
    _script(repo / ".git/hooks/post-checkout", SIGNAL_AND_HANG)
    said = _ended(tmp_path, repo, tree)
    assert "SIGTERM ended the merge during git rebase" in said and "nothing landed" in said
    assert _where(repo, tree) == before
    assert set((tmp_path / "seen").read_text(encoding="utf-8").split()) == {"held"}
    _lands_now(tmp_path, repo, tree)


@pytest.mark.parametrize("name", ["TERM", "HUP", "INT"])
def test_a_signal_as_the_rebase_finishes_puts_the_candidate_back(tmp_path, monkeypatch, name):
    """The branch has moved by then, so aborting a rebase is not enough."""
    repo, tree = _candidate_to_rebase(tmp_path, monkeypatch)
    before = _where(repo, tree)
    _standin_git(tmp_path, f"""if [ "$verb" = rebase ]; then
        "$REAL" "$@"; code=$?; kill -{name} "$TOOL"; exit $code; fi""")
    said = _ended(tmp_path, repo, tree)
    assert f"SIG{name} ended the merge" in said and "nothing landed" in said
    assert _where(repo, tree) == before
    _lands_now(tmp_path, repo, tree)


def test_a_signal_before_the_rebase_starts_keeps_edits_in_the_candidate_tree(tmp_path,
                                                                             monkeypatch):
    """Git refuses to rebase over uncommitted work; a put-back must not discard it instead."""
    repo, tree = _candidate_to_rebase(tmp_path, monkeypatch)
    (tree / "src/rsched/feature.py").write_text("x = 'uncommitted'\n", encoding="utf-8")
    _standin_git(tmp_path, f'if [ "$verb $4" = "rebase main" ]; then {SIGNAL_AND_HANG} fi')
    assert "nothing landed" in _ended(tmp_path, repo, tree)
    assert "uncommitted" in (tree / "src/rsched/feature.py").read_text(encoding="utf-8")


def test_a_signal_between_the_fast_forward_and_the_push_puts_main_back(tmp_path, monkeypatch):
    repo, tree = _candidate_to_rebase(tmp_path, monkeypatch)
    before = _where(repo, tree)
    _script(repo / ".git/hooks/post-merge", 'kill -TERM "$TOOL"')
    _standin_git(tmp_path, '[ "$verb" = push ] && echo pushed >> "$SEEN"')
    said = _ended(tmp_path, repo, tree)
    assert "SIGTERM ended the merge" in said and "nothing landed" in said
    assert _where(repo, tree) == before
    assert _git(tmp_path / "origin.git", "rev-parse", "main") == before[0]
    assert not (tmp_path / "seen").exists(), "the push was started after the signal"
    _lands_now(tmp_path, repo, tree)


def test_a_signal_during_the_push_ends_it_before_the_lease_is_free(tmp_path, monkeypatch):
    """The origin's hook hangs in a process group of its own, as a hook under `timeout` does. It
    is ended while the lease is held, and origin, asked then, does not hold the release."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    before = _where(repo, tree)
    _script(tmp_path / "slow", SIGNAL_AND_HANG)
    _script(tmp_path / "origin.git/hooks/pre-receive", f'timeout 20 "{tmp_path / "slow"}"')
    said = _ended(tmp_path, repo, tree)
    assert "SIGTERM ended the merge during git push" in said and "nothing landed" in said
    assert "read origin's main before merging again" in said
    assert _where(repo, tree) == before
    assert _git(tmp_path / "origin.git", "rev-parse", "main") == before[0]
    assert set((tmp_path / "seen").read_text(encoding="utf-8").split()) == {"held"}
    _lands_now(tmp_path, repo, tree)


#: A push that arrives and then does not return.
PUSH_ARRIVES = f"""if [ "$verb" = push ]; then
"$REAL" "$@"; touch "$SEEN.pushed"; {SIGNAL_AND_HANG} fi
"""


def test_a_signalled_push_that_origin_took_is_not_taken_back(tmp_path, monkeypatch):
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _standin_git(tmp_path, PUSH_ARRIVES)
    said = _ended(tmp_path, repo, tree)
    held = _git(tmp_path / "origin.git", "rev-parse", "main")
    assert "the release LANDED" in said and held[:12] in said and "back at" not in said
    assert _git(repo, "rev-parse", "main") == held == _git(repo, "rev-parse", "audit/cand")


def test_a_signalled_push_that_origin_cannot_answer_for_is_unknown(tmp_path, monkeypatch):
    """The connection is gone and the tracking ref never moved. Nothing on this side says
    whether the release landed, so nothing is undone and the caller is sent to origin."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _standin_git(tmp_path, PUSH_ARRIVES.replace(
        'touch "$SEEN.pushed"', 'touch "$SEEN.pushed"; "$REAL" -C "$2" update-ref '
        'refs/remotes/origin/main main~2') + '[ "$verb" = fetch ] && [ -e "$SEEN.pushed" ] && exit 1')
    said = _ended(tmp_path, repo, tree)
    assert "UNKNOWN" in said and "Read origin's main" in said
    assert "back at" not in said and "nothing landed" not in said
    assert _git(repo, "rev-parse", "main") == _git(tmp_path / "origin.git", "rev-parse", "main")


def test_a_push_ended_by_the_same_signal_as_the_tool_is_unknown_too(tmp_path, monkeypatch):
    """Stopping a whole service signals git as well, so the push fails by itself before the tool
    can end it. That is still a cut push and not one origin refused."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _standin_git(tmp_path, """if [ "$verb" = push ]; then
        "$REAL" "$@"; touch "$SEEN.pushed"
        "$REAL" -C "$2" update-ref refs/remotes/origin/main main~2
        kill -TERM "$TOOL"; exit 143; fi
        [ "$verb" = fetch ] && [ -e "$SEEN.pushed" ] && exit 1""")
    said = _ended(tmp_path, repo, tree)
    assert "SIGTERM ended the merge during git push" in said and "UNKNOWN" in said
    assert "back at" not in said and "nothing landed" not in said
    assert _git(repo, "rev-parse", "main") == _git(tmp_path / "origin.git", "rev-parse", "main")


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
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _standin_git(tmp_path, PUSH_LOOKS_FAILED + THEN_ORIGIN_IS_GONE)
    said = _ended(tmp_path, repo, tree)
    assert "UNKNOWN" in said and "Read origin's main" in said
    assert "back at" not in said and "nothing landed" not in said
    held = _git(tmp_path / "origin.git", "rev-parse", "main")
    assert _git(repo, "rev-parse", "main") == held == _git(repo, "rev-parse", "audit/cand")


def _push_out_of_time(monkeypatch, seconds: float) -> None:
    """Give the push alone a clock of `seconds`."""
    real = merge_to_main._run_git

    def timed(repo: Path, args: tuple[str, ...], timeout: float | None = None):
        return real(repo, args, seconds if args[0] == "push" else timeout)

    monkeypatch.setattr(merge_to_main, "_run_git", timed)


def test_a_push_out_of_time_is_put_back_once_origin_says_it_holds_nothing(tmp_path, monkeypatch):
    """Origin's answer decides, and the caller is told what it cannot rule out: what origin had
    already received can still finish there."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    before = _where(repo, tree)
    _script(tmp_path / "origin.git/hooks/pre-receive", "sleep 20")
    _push_out_of_time(monkeypatch, 1)
    with pytest.raises(merge_to_main.MergeRefused) as refused:
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    said = str(refused.value)
    assert "did not finish in" in said and "nothing landed" in said
    assert "read origin's main before merging again" in said
    assert _where(repo, tree) == before
    _lands_now(tmp_path, repo, tree)


def test_a_push_out_of_time_with_origin_gone_is_unknown(tmp_path, monkeypatch):
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _script(tmp_path / "origin.git/hooks/pre-receive", f'mv "{tmp_path / "origin.git"}" '
                                                       f'"{tmp_path / "gone.git"}"; sleep 20')
    _push_out_of_time(monkeypatch, 1)
    with pytest.raises(merge_to_main.MergeRefused, match="UNKNOWN") as refused:
        merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert "nothing landed" not in str(refused.value)
    assert _git(repo, "rev-parse", "main") == _git(repo, "rev-parse", "audit/cand")


def test_a_version_file_that_cannot_be_written_puts_the_candidate_back(tmp_path, monkeypatch):
    """The disk fills between the two files: the candidate is rebased, half numbered, and
    nothing is committed. That is undone like every other failure on the way."""
    repo, tree = _candidate_to_rebase(tmp_path, monkeypatch)
    before = _where(repo, tree)
    real = Path.write_text

    def full(self: Path, *args, **kwargs):
        if self == tree / merge_to_main.VERSION_FILE:
            raise OSError(28, "No space left on device")
        return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", full)
        with pytest.raises(merge_to_main.MergeRefused, match=r"No space left.*nothing landed"):
            merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert _where(repo, tree) == before
    _lands_now(tmp_path, repo, tree)


def test_a_push_that_cannot_be_read_back_still_says_the_release_landed(tmp_path, monkeypatch):
    """Git took the push, so origin holds the release; only the check after it failed."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _standin_git(tmp_path, '[ "$verb" = push ] && touch "$SEEN.pushed"\n' + THEN_ORIGIN_IS_GONE)
    said = _ended(tmp_path, repo, tree)
    held = _git(tmp_path / "origin.git", "rev-parse", "main")
    assert "the release LANDED" in said and held[:12] in said and "back at" not in said
    assert _git(repo, "rev-parse", "main") == held == _git(repo, "rev-parse", "audit/cand")


def test_a_push_on_top_of_the_release_does_not_unland_it(tmp_path, monkeypatch):
    """Another push may follow before origin is read back: its main is then past the release and
    still holds it."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    origin = tmp_path / "origin.git"
    who = "-c user.name=other -c user.email=other@example.invalid"
    _script(origin / "hooks/post-receive", 'read -r _ new ref\n'
            f'next=$(git {who} commit-tree "$new^{{tree}}" -p "$new" -m "pushed on top")\n'
            'git update-ref "$ref" "$next"')
    out = merge_to_main.merge(repo, tree, "audit/cand", "111")
    assert out["commit"] == _git(repo, "rev-parse", "main")
    assert out["origin"] == _git(origin, "rev-parse", "main") != out["commit"]


def test_a_second_signal_does_not_cut_the_put_back_short(tmp_path, monkeypatch):
    """Every git call of the put-back is met by another signal and still runs to its end."""
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    before = _where(repo, tree)
    _script(tmp_path / "origin.git/hooks/pre-receive", f'touch "$SEEN.push"\n{SIGNAL_AND_HANG}')
    _standin_git(tmp_path, """if [ -e "$SEEN.push" ]; then
        kill -TERM "$TOOL"; kill -HUP "$TOOL"; kill -INT "$TOOL"; sleep 0.3; fi""")
    said = _ended(tmp_path, repo, tree)
    assert "nothing landed" in said
    assert _where(repo, tree) == before


def test_a_signal_after_the_push_reports_the_release_as_landed(tmp_path, monkeypatch):
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    _standin_git(tmp_path, """[ -e "$SEEN.push" ] && kill -TERM "$TOOL"
        [ "$verb" = push ] && touch "$SEEN.push" """)
    said = _ended(tmp_path, repo, tree)
    assert "came after the push, and the release LANDED" in said
    assert _git(repo, "rev-parse", "main") == _git(tmp_path / "origin.git", "rev-parse", "main")


def test_a_signal_while_waiting_for_the_lease_moves_nothing(tmp_path, monkeypatch):
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    before = _where(repo, tree)
    with (tmp_path / "merge.lock").open("a+") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        proc = _cli(tmp_path, repo, tree, "merge", "--gate-stamp", "111")
        while str(tmp_path / "merge.lock") not in _open_files(proc.pid):
            assert proc.poll() is None, "the merge did not wait for the lease"
            time.sleep(0.05)
        proc.send_signal(signal.SIGTERM)
        said = proc.communicate(timeout=30)[1]
    assert proc.returncode == 1 and "nothing had moved" in said
    assert _where(repo, tree) == before


def _open_files(pid: int) -> set[str]:
    found = set()
    for link in Path(f"/proc/{pid}/fd").glob("*"):
        with contextlib.suppress(OSError):
            found.add(str(link.readlink()))
    return found


@pytest.mark.parametrize("call", [("plan",), ("merge", "--gate-stamp", "111", "--dry-run")])
def test_a_signalled_plan_or_dry_run_writes_nothing(tmp_path, monkeypatch, call):
    repo, tree = _landable(tmp_path, monkeypatch)
    _stamped(repo, tree)
    before = (_git(repo, "for-each-ref"), _where(repo, tree))
    _standin_git(tmp_path, 'if [ "$verb" = merge-base ]; then kill -TERM "$TOOL"; sleep 20; fi')
    proc = _cli(tmp_path, repo, tree, *call)
    said = proc.communicate(timeout=30)[1]
    assert proc.returncode == 1 and "nothing had moved" in said
    assert (_git(repo, "for-each-ref"), _where(repo, tree)) == before
    assert _left_alive(tmp_path) == [] and not (tmp_path / "merge.lock").exists()
