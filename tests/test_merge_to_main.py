"""The merge step that assigns the version and classifies what main gained under a candidate."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

MERGE = Path(__file__).resolve().parents[1] / "deploy/merge-to-main.py"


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
    """Prose no test OPENS: the changelog, the readme, a narrative doc. A document the suite
    reads as data is not in this class, which is what `PROSE_THE_SUITE_READS` names."""
    delta = merge_to_main.classify(["CHANGELOG.md", "docs/architecture.md", "README.md"])
    assert delta.kind == "prose"
    assert "nothing" in delta.owes


def test_leaf_test_modules_owe_only_themselves_and_quality():
    delta = merge_to_main.classify(["tests/test_loop.py", "tests/ui/test_flows.py", "docs/a.md"])
    assert delta.kind == "tests"
    assert delta.modules == ["tests/test_loop.py", "tests/ui/test_flows.py"]
    assert "quality" in delta.owes


@pytest.mark.parametrize("name", [
    "src/rsched/engine/loop/loop.py",          # source anything reaches
    "static/components/transcript/transcript.js",    # the browser suite executes it
    "tests/conftest.py",                  # every test is handed its fixtures
    "tests/ui/conftest.py",               # the same, for the browser suite
    "tests/helpers.py",                   # a shared builder many modules import
    "tests/ui/helpers.py",                # the browser suite's own shared helper
    "tests/scripted_run.py",              # any builder module, named in no list
    "tests/production_guard.py",          # a floor the conftest imports into every test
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
# The first real use of this script, 0.588.0's own release, answered 0.589.0 when main had
# shipped 0.587.0. The script lives in `deploy/`, so the candidate's worktree holds a copy, that
# copy is what a run calls, and `parents[1]` therefore resolved to the WORKTREE: the next version
# came from the candidate's own CHANGELOG (the number it had just written), the gate evidence was
# looked for under a path only the main checkout has, and the fast-forward would have run in a
# tree that already had the candidate branch checked out — merging nothing while reporting
# success. These hold the resolution from both ends.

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
    as the gated commit and the stages that actually ran."""
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", branch], capture_output=True,
                          text=True, check=True, timeout=60).stdout.strip()
    return {"verdict": "green", "mode": "release", "dirty": [], "commit": head,
            "stages_run": list(stages), **over}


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
    """Prose can change no test outcome — that is `classify`'s own partition — so a CHANGELOG
    tweak after the gate ran does not force a 25-minute re-gate."""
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


def test_prose_the_suite_reads_as_data_is_not_a_free_delta():
    """"Prose can change no test outcome" is false for the documents tests OPEN: the prompt
    anatomy is held byte-for-byte against the projection, and the designs file's headings are
    read as orders. Those owe what a test module owes."""
    assert merge_to_main.classify(["docs/prompt-anatomy.md"]).kind != "prose"
    assert merge_to_main.classify(["docs/designs.md"]).kind != "prose"
    assert merge_to_main.classify(["docs/architecture.md"]).kind == "prose"


# ---- a whole merge, against a repository with an origin to push to ----------------------

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                          check=True, timeout=60).stdout.strip()


def _landable(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    """A repo with an origin and a committed candidate — everything a real merge needs."""
    monkeypatch.setattr(merge_to_main, "LEASE", tmp_path / "merge.lock")
    repo, tree = _repo_with_worktree(tmp_path)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", str(origin))
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "--quiet", "origin", "main")
    (tree / "src/rsched/feature.py").write_text("x = 1\n", encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "commit", "--quiet", "-m", "the candidate")
    return repo, tree


@pytest.mark.parametrize(("field", "value", "match"), [
    ("dirty", ["src/rsched/x.py"], "not clean"),
    ("dirty", None, "unknown is not clean"),
    ("commit", None, "records no commit"),
    ("stages_run", ["ui"], "never ran"),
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
