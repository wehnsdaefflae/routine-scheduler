"""The rules the merge tool (`deploy/merge-to-main.py`) decides by, one at a time: the number a
release is given, what a change owes the gate, and which gate stamp covers a candidate. Whole
merges are test_merge_lands.py; one ended by a signal is test_merge_signals.py."""

from __future__ import annotations

import subprocess

import pytest

from merge_builders import (
    MERGE,
    changelog,
    commit,
    covering,
    evidence,
    merge_to_main,
    repo_with_worktree,
)

Refused = merge_to_main.MergeRefused


# ---- the version is assigned at MERGE time -------------------------------------------------

@pytest.mark.parametrize(("shipped", "following"), [
    (("0.583.0", "0.582.0"), "0.584.0"),
    (("1.0.0", "0.786.0"), "1.1.0"),
])
def test_the_next_version_is_the_minor_above_what_main_shipped(shipped, following):
    assert merge_to_main.next_version(changelog(*shipped)) == following


def test_a_candidate_whose_number_main_took_is_renumbered_in_its_top_header_alone():
    """No conflict is resolved by hand; every header below the top is history main carries, and
    the new one still reads as the header grammar the release checks pin."""
    log, init = merge_to_main.renumber(changelog("0.581.0", "0.580.0"),
                                       '__version__ = "0.581.0"\n', "0.584.0", "2026-11-23")
    assert merge_to_main.HEADER.findall(log) == [("0", "584", "0", "2026-11-23"),
                                                 ("0", "580", "0", "2026-11-22")]
    assert init == '__version__ = "0.584.0"\n'


def test_a_minor_candidate_under_a_major_main_shipped_is_the_next_minor_of_it():
    shipped = changelog("1.0.0", "0.786.0")
    assert merge_to_main.landing_version(shipped, shipped, changelog("0.787.0", "1.0.0", "0.786.0"),
                                         '__version__ = "0.787.0"\n') == "1.1.0"


def test_a_changelog_with_no_release_header_is_refused_not_guessed():
    with pytest.raises(Refused):
        merge_to_main.next_version("# Changelog\n\nnothing shipped yet\n")


@pytest.mark.parametrize("init", ["x = 1\n", '__version__ = "a"\n__version__ = "b"\n'],
                         ids=["never", "twice"])
def test_a_version_not_declared_exactly_once_is_refused(init):
    """Two would leave one behind, and none means this is not the file the caller thinks."""
    with pytest.raises(Refused):
        merge_to_main.renumber(changelog("0.581.0"), init, "0.584.0", "2026-11-22")


# ---- the re-gate rule is code, not judgement -----------------------------------------------

@pytest.mark.parametrize(("files", "kind", "stages"), [
    ([], "prose", ()),                            # an unmoved main
    (["README.md", "NOTES.txt"], "prose", ()),    # root documents under no contract
    (["tests/engine/loop/test_finish_turn.py"], "tests", ("quality", "fast")),
    (["tests/ui/run/test_composer.py", "README.md"], "tests", ("quality", "ui")),
    (["src/rsched/x.py"], "source", ("quality", "fast", "ui")),
    ([*(f"NOTES-{n}.txt" for n in range(50)), "src/rsched/x.py"],
     "source", ("quality", "fast", "ui")),        # the dearest file decides for all
])
def test_a_delta_owes_the_stages_that_run_what_it_changed(files, kind, stages):
    delta = merge_to_main.classify(files)
    assert (delta.kind, delta.owed_stages) == (kind, stages)
    if kind == "tests":
        assert delta.modules == [name for name in files if name.startswith("tests/")]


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
def test_what_any_test_can_read_is_source(name):
    """"Prose can change no test outcome" is false for every document a test opens, and the
    suite reads whole directories of them."""
    delta = merge_to_main.classify(["README.md", name])
    assert delta.kind == "source"
    assert "full re-gate" in delta.owes


# ---- the lease is taken only by a green candidate ------------------------------------------

@pytest.fixture
def tree(tmp_path):
    """The directory a stamp under `tmp_path` was, or was not, made over."""
    (tmp_path / "wt").mkdir()
    return tmp_path / "wt"


@pytest.mark.parametrize("verdict", ["green", "flaky"])
def test_a_releasable_stamp_over_this_tree_is_accepted(tmp_path, tree, verdict):
    evidence(tmp_path, "111", {"verdict": verdict, "root": str(tree)})
    assert merge_to_main.gate_verdict(tmp_path, "111", tree)["verdict"] == verdict


@pytest.mark.parametrize(("left", "match"), [
    *(({"verdict": verdict}, "not green") for verdict in ("red", "timeout", "started",
                                                          "unfinished")),
    # a stamp covers BYTES: a sibling's green verdict says nothing about this candidate
    ({"verdict": "green", "root": "/elsewhere"}, "ran over"),
    # the gate writes its result last, so a torn one means it died writing it
    ('{"verdict": "gre', "not readable JSON"),
    (None, "no recorded result"),
], ids=["red", "timeout", "started", "unfinished", "another tree", "torn", "none"])
def test_any_other_stamp_takes_no_lease(tmp_path, tree, left, match):
    if left is not None:
        evidence(tmp_path, "111", left if isinstance(left, str) else {"root": str(tree), **left})
    with pytest.raises(Refused, match=match):
        merge_to_main.gate_verdict(tmp_path, "111", tree)


# ---- the stamp must IDENTIFY and COVER the bytes it merges ---------------------------------

@pytest.mark.parametrize(("field", "value", "match"), [
    ("dirty", ["src/rsched/x.py"], "not clean"),
    ("dirty", None, "unknown is not clean"),          # git could not answer
    ("dirty", "absent", "records no dirty list"),
    ("commit", "absent", "records no commit"),        # a stale private copy of the gate
    ("stages_run", "absent", "does not say which stages"),
])
def test_a_stamp_that_cannot_say_what_it_judged_is_refused(tmp_path, field, value, match):
    repo, _tree = repo_with_worktree(tmp_path)
    summary = covering(repo, **{field: value})
    if value == "absent":
        del summary[field]
    with pytest.raises(Refused, match=match):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")


def test_a_stamp_covers_its_head_and_free_prose_after_it_but_no_source(tmp_path):
    """Free prose can change no test outcome, which is `classify`'s own partition."""
    repo, tree = repo_with_worktree(tmp_path)
    summary = covering(repo)
    out = merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")
    assert (out["commits_since"], out["owed_stages"]) == ("none", [])
    commit(tree, {"NOTES.md": "words\n"}, "prose only")
    assert merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")[
        "commits_since"] == "prose"
    commit(tree, {"src/rsched/late.py": "x = 1\n"}, "a late source edit")
    with pytest.raises(Refused, match="files since are source"):
        merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")


@pytest.mark.parametrize(("ran", "missing"), [
    (("quality",), r"\['fast', 'ui'\] never ran"),
    (("ui",), r"\['quality', 'fast'\] never ran"),    # `release --from ui`, mode `release`
    (("quality", "fast", "ui"), None),
], ids=["quality only", "resumed from ui", "a whole release"])
def test_a_source_candidate_needs_a_stamp_that_ran_every_stage(tmp_path, ran, missing):
    """What the verdict says it RAN decides, never the word its mode records."""
    repo, tree = repo_with_worktree(tmp_path)
    commit(tree, {"src/rsched/feature.py": "x = 1\n"}, "a source candidate")
    summary = covering(repo, stages_run=list(ran))
    if missing:
        with pytest.raises(Refused, match=missing):
            merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")
        return
    out = merge_to_main.stamp_covers(repo, summary, "audit/cand", "111")
    assert (out["owed_stages"], out["stages_run"]) == (["quality", "fast", "ui"],
                                                       ["fast", "quality", "ui"])


# ---- WHICH checkout is the main one --------------------------------------------------------

def test_the_main_checkout_is_found_from_inside_a_worktree(tmp_path):
    """A candidate's worktree holds a copy of the script, and that copy is what a run calls:
    resolved from its own location, main would be the candidate."""
    repo, tree = repo_with_worktree(tmp_path)
    for start in (tree, repo):
        assert merge_to_main.main_worktree(start).resolve() == repo.resolve()


def test_the_next_version_is_read_from_mains_ref_and_from_no_checkouts_files(tmp_path):
    """The candidate has numbered itself, and a session mid-release has edited the file in the
    main checkout: neither is something main has shipped."""
    repo, tree = repo_with_worktree(tmp_path)
    (tree / "CHANGELOG.md").write_text(changelog("0.588.0", "0.587.0"), encoding="utf-8")
    (repo / "CHANGELOG.md").write_text(changelog("0.599.0", "0.587.0"), encoding="utf-8")
    for start in (repo, tree):
        assert merge_to_main.next_version(merge_to_main.main_changelog(start)) == "0.588.0"


# ---- the CLI's own contract ----------------------------------------------------------------

def test_the_command_line_tells_a_usage_error_from_a_refusal(tmp_path):
    """Exit 2 and the missing flag; exit 1 and the reason, never a traceback."""
    def call(*argv):
        return subprocess.run([str(MERGE), "merge", "--branch", "audit/x", *argv],
                              capture_output=True, text=True, check=False, timeout=60)

    usage = call()
    assert usage.returncode == 2
    assert "--gate-stamp" in usage.stderr
    refusal = call("--repo", str(tmp_path), "--gate-stamp", "nosuch")
    assert refusal.returncode == 1
    assert refusal.stderr.startswith("merge-to-main:")
    assert "nosuch" in refusal.stderr
