"""What the gate leaves behind and what it is about: a verdict names the bytes its stages saw and
the script that judged them, a tree that moves under the gate is a red, and recording — progress
rows, memory samples — may cost the record but never the run it describes."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from gate_builders import (
    CHECKOUT,
    GATE_DIR,
    _gate_evidence,  # noqa: F401 — autouse: the evidence directory is the test's own
    catch_popen,
    commit_all,
    gate_tree,
    gated,
    git,
    hang_git,
    load_gate,
    load_script,
    stage,
)

MODES = [("release", "--budget", "9000"), ("quality",), ("tests", "-q")]


@pytest.fixture
def repo(tmp_path) -> Path:
    return gate_tree(tmp_path / "tree")


# ---- which bytes a verdict is about --------------------------------------------------------

def test_a_release_verdict_names_the_bytes_the_stages_saw_and_the_stages_that_ran(
        gate_evidence, repo):
    """What the merge keys on, through a whole release: the head, the clean tree, this script's
    hash and every stage that ran — and from a `--from ui` resume, the one stage that did."""
    gate = load_gate()
    code, summary = gated(gate, gate_evidence, repo, "release", "--budget", "9000")
    assert (code, summary["verdict"], summary["mode"]) == (0, "green", "release")
    assert (summary["commit"], summary["dirty"]) == (git(repo, "rev-parse", "HEAD"), [])
    assert summary["stages_run"] == ["fast", "quality", "ui"]
    assert summary["root"] == str(repo)
    script = summary["gate_script"]
    assert script == gate._script_identity()
    assert script["path"].endswith("candidate_gate.py")
    assert len(script["sha256"]) == 64

    code, resumed = gated(load_gate(), gate_evidence, repo, "release", "--from", "ui",
                          "--budget", "9000")
    assert (code, resumed["verdict"], resumed["stages_run"]) == (0, "green", ["ui"])


def test_a_box_that_never_gated_gets_its_evidence_directory(monkeypatch, tmp_path, repo):
    evidence = tmp_path / "never" / "gated"
    monkeypatch.setenv("AUDIT_GATE_EVIDENCE", str(evidence))
    code, summary = gated(load_gate(), evidence, repo, "tests", "-q")
    assert (code, summary["verdict"]) == (0, "green")


def test_an_attached_verdict_names_its_commit_and_its_script(gate_evidence, repo):
    code, summary = gated(load_gate(), gate_evidence, repo, "tests", "-q")
    assert (code, summary["commit"]) == (0, git(repo, "rev-parse", "HEAD"))
    assert len(summary["gate_script"]["sha256"]) == 64
    assert summary["stages_run"] == [], "it is no stage of a release"


def test_a_tree_git_cannot_read_records_unknown_and_never_clean(tmp_path):
    identity = load_gate()._identity(tmp_path / "not-a-repo")
    assert (identity["commit"], identity["dirty"]) == (None, None)


@pytest.mark.parametrize("mode", MODES, ids=lambda mode: mode[0])
@pytest.mark.parametrize(("change", "says"), [("commit", "moved"), ("edit", "changed")])
def test_a_tree_that_moves_under_the_gate_is_a_red_over_the_head_it_started_on(
        gate_evidence, repo, mode, change, says):
    """Every mode reads the tree BEFORE its first stage and again at the end: read at the end
    alone, the new bytes would be recorded as gated by stages that never saw them."""
    started_on = git(repo, "rev-parse", "HEAD")

    def move():
        (repo / "src" / "rsched" / "__init__.py").write_text("edited\n")
        if change == "commit":
            commit_all(repo, "made while the gate ran")

    code, summary = gated(load_gate(), gate_evidence, repo, *mode, during=move)
    assert (code, summary["verdict"]) == (1, "red")
    assert (summary["commit"], summary["dirty"]) == (started_on, [])
    assert f"{says} under the gate" in summary["stages"][-1]["failed"][0]


def test_a_tree_that_became_unreadable_under_the_gate_is_a_red(gate_evidence, repo):
    """Unknown is not clean, at the end as at the start."""
    gate, readings = load_gate(), iter([()])
    gate._tree_dirty = lambda root: next(readings, None)
    code, summary = gated(gate, gate_evidence, repo, "release", "--budget", "9000")
    assert (code, summary["verdict"], summary["dirty"]) == (1, "red", [])
    assert "unreadable when it ended" in summary["stages"][-1]["failed"][0]


@pytest.mark.slow
def test_a_git_call_out_of_time_is_terminated_and_its_answer_is_unknown(
        tmp_path, monkeypatch, gate_evidence, repo):
    """Git removes its lock files on SIGTERM and cannot on SIGKILL, so the gate ends a git call
    that outlives its clock with the first."""
    gate, signals = load_gate(), hang_git(tmp_path, monkeypatch)
    gate._GIT_TIMEOUT_S = 0.3
    _code, summary = gated(gate, gate_evidence, repo, "quality")
    assert (summary["commit"], summary["dirty"]) == (None, None)
    assert signals() == ["TERM"] * 4


# ---- the files -----------------------------------------------------------------------------

def test_a_result_file_is_never_found_half_written(gate_evidence, monkeypatch):
    """`status` and the merge read a result's existence as "this gate is finished", so it is
    written beside its name and moved into place whole."""
    seen = []
    real_replace = Path.replace

    def watched(self, target):
        seen.append((self.name, json.loads(self.read_text())["verdict"], Path(target).exists()))
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", watched)
    load_gate()._record_attached(gate_evidence, "9000", CHECKOUT, stage("tests"))
    assert seen == [("9000.result.json.partial", "green", False)]
    assert [p.name for p in gate_evidence.iterdir()] == ["9000.result.json"]


def test_the_evidence_fold_reads_a_release_back_from_the_gates_own_directory(
        gate_evidence):
    """It runs as a script beside the gate and has no evidence default of its own, so with no
    `--evidence` it must find what a release left where the gate was told to write it."""
    (gate_evidence / "1000-release.result.json").write_text(json.dumps(
        {"verdict": "green", "flake_ratio": None, "stages": [stage("fast")]}))
    (gate_evidence / "1001-tests.result.json").write_text(json.dumps(
        {"verdict": "red", "stages": [stage("tests", exit_code=1)]}))
    done = subprocess.run([sys.executable, str(GATE_DIR / "gate_evidence_fold.py"), "--json"],
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    folded = json.loads(done.stdout)
    assert [(row["stamp"], row["verdict"]) for row in folded["verdicts"]] == [
        ("1000-release", "green")]
    assert folded["window"] == "release stamps only"


def test_a_progress_row_that_cannot_be_written_never_fails_the_session(tmp_path, monkeypatch):
    """`record()` runs inside pytest's runtest hooks, where any raise is an INTERNALERROR that
    ends the whole session with no recorded failure. What CAN be written still is: a guard that
    swallowed success too would leave the ledger silently empty."""
    progress = load_script("gate_progress")
    monkeypatch.setenv("AUDIT_GATE_PROGRESS", "/x/does/not/exist/progress.jsonl")
    progress.record("report", nodeid="t::unwritable")
    ledger = tmp_path / "progress.jsonl"
    monkeypatch.setenv("AUDIT_GATE_PROGRESS", str(ledger))
    progress.record("report", nodeid="t::unserializable", blob=object())
    progress.record("report", nodeid="t::fine", phase="call", outcome="passed")
    assert [json.loads(line)["nodeid"] for line in ledger.read_text().splitlines()] == ["t::fine"]


# ---- memory --------------------------------------------------------------------------------

@pytest.fixture
def metered():
    """A gate whose cgroup is readable and says 2048 of 8192, 1024 of it held."""
    gate = load_gate()
    gate._cgroup_int = {"memory.current": 2048, "memory.max": 8192, "memory.peak": 4096}.get
    gate._cgroup_events = lambda: {"high": 0, "max": 0, "oom": 0, "oom_kill": 0}
    gate._held_bytes = lambda: 1024
    return gate


def test_a_stage_row_names_its_peak_and_what_it_held(metered):
    row = metered._MemoryWatch("fast").start().finish(1.5)
    assert (row["stage"], row["scope"], row["covers_stage_work"]) == (
        "fast", "engine-container", True)
    assert (row["peak_bytes"], row["limit_bytes"], row["peak_pct_of_limit"]) == (2048, 8192, 25.0)
    assert (row["held_peak_bytes"], row["held_pct_of_limit"]) == (1024, 12.5)


def test_a_browser_row_says_it_does_not_cover_the_browsers(metered):
    """They run in a sibling container whose cgroup this process cannot read, so a near-idle
    peak describes the gate's client."""
    assert metered._MemoryWatch("ui").start().finish(2.0)["covers_stage_work"] is False


def test_the_record_of_peaks_outlives_the_evidence_pruning(metered, gate_evidence):
    """The caps are set from weeks of peaks, so the file has no stamp a prune would group by."""
    for stamp, label in (("12345", "fast"), ("12346", "ui")):
        metered._record_memory(gate_evidence, stamp, metered._MemoryWatch(label).start().finish(1))
        (gate_evidence / f"{stamp}-fast.log").write_text("x")
    metered._prune_evidence(gate_evidence, keep=1)
    rows = [json.loads(line)
            for line in (gate_evidence / metered.MEMORY_PEAKS).read_text().splitlines()]
    assert [(row["stamp"], row["stage"]) for row in rows] == [("12345", "fast"), ("12346", "ui")]
    assert all(row["at"] for row in rows)
    assert not (gate_evidence / "12345-fast.log").exists()


def test_an_unreadable_cgroup_and_an_unwritable_record_cost_the_sample_only():
    gate = load_gate()
    gate.CGROUP = Path("/no/such/cgroup")
    watch = gate._MemoryWatch("fast").start()
    assert watch._thread is None
    assert watch.finish(1.0) == {}
    assert gate._held_bytes() is None, "unknown, never zero"
    gate._record_memory(Path("/no/such/dir"), "s", {"stage": "fast"})


@pytest.mark.parametrize(("events", "killed"), [
    # the counters are cumulative for the cgroup's whole life: only what MOVED is this stage's
    ([{"oom": 38, "oom_kill": 8}, {"oom": 38, "oom_kill": 8}], None),
    ([{"oom": 38, "oom_kill": 8}, {"oom": 40, "oom_kill": 13}], 5),
], ids=["kills before the stage", "kills during it"])
def test_an_oom_kill_reaches_the_stage_verdict_as_the_hosts_fault(
        metered, monkeypatch, tmp_path, events, killed):
    """A stage that lost workers to the kernel ends with no failure at all, and "the host ran out
    of memory" and "the candidate is broken" call for opposite actions."""
    readings = iter(events)
    metered._cgroup_events = lambda: next(readings, events[-1])
    catch_popen(metered, monkeypatch)
    verdict = metered._pytest(CHECKOUT, {}, tmp_path, "s", "fast", 60, [], "PY")
    assert verdict["memory"]["peak_bytes"] == 2048
    assert verdict["memory"].get("oom_kill") == killed
    note = verdict.get("crash_note", "")
    assert ("OOM-killed 5" in note and "not the candidate failing" in note) == bool(killed)


def test_the_verdict_carries_the_figures_an_alarm_rests_on(metered, monkeypatch, tmp_path):
    """R4365 read `peak_pct_of_limit` as a ceiling, but it counts reclaimable page cache and
    sits near 100% on a healthy stage; the held share and the reclaim-at-limit count are what
    bear weight, so they travel in the verdict beside it and say which is which."""
    readings = iter([{"max": 4, "oom_kill": 0}, {"max": 1895, "oom_kill": 0}])
    metered._cgroup_events = lambda: next(readings, {"max": 1895, "oom_kill": 0})
    catch_popen(metered, monkeypatch)
    verdict = metered._pytest(CHECKOUT, {}, tmp_path, "s", "fast", 60, [], "PY")
    memory = verdict["memory"]
    assert (memory["peak_pct_of_limit"], memory["held_pct_of_limit"]) == (25.0, 12.5)
    assert memory["ceiling_events"] == 1891
    assert "oom_kill" not in memory
    assert "held_pct_of_limit" in memory["alarm_rests_on"]
    assert "page cache" in memory["alarm_rests_on"]


def test_a_figure_the_cgroup_did_not_give_is_absent_from_the_verdict_not_zero(
        metered, monkeypatch, tmp_path):
    """A zero held share or a zero event count would read as a measured calm; the gate states
    only what it read."""
    metered._held_bytes = lambda: None
    metered._cgroup_events = lambda: {"max": 7, "oom_kill": 0}
    catch_popen(metered, monkeypatch)
    memory = metered._pytest(CHECKOUT, {}, tmp_path, "s", "fast", 60, [], "PY")["memory"]
    assert "held_pct_of_limit" not in memory
    assert "ceiling_events" not in memory
    assert memory["peak_pct_of_limit"] == 25.0
