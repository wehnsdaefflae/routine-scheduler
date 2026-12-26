"""The restore rule, enforced by the gate: a release is refused while the changes of the last red
over the same tree are still in it, and every doubt falls OPEN — a refusal nobody can get past
would block every release on the box."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from gate_builders import (
    CHECKOUT,
    _gate_evidence,  # noqa: F401 — autouse: the evidence directory is the test's own
    load_gate,
    run_main,
    stage,
)

#: The red's own diff, and what the tree is said to hold: the live tree's state is no premise.
PINNED = ("src/rsched/__init__.py", "tests/test_thing.py")


@pytest.fixture
def gate():
    gate = load_gate()
    gate._tree_dirty = lambda root: PINNED
    return gate


def _result(evidence: Path, stamp: str, *, root=CHECKOUT, dirty=PINNED, verdict="red",
            stages=None) -> None:
    """The result file a release left behind."""
    (evidence / f"{stamp}.result.json").write_text(json.dumps({
        "verdict": verdict, "mode": "release", "root": str(root), "dirty": list(dirty),
        "stages": stages or [stage("fast", exit_code=1, failed=["tests/t.py::test_x"])],
        "flaky": [], "real_failures": ["tests/t.py::test_x"]}))


@pytest.mark.parametrize("still_dirty", [PINNED, PINNED[1:]], ids=["untouched", "half restored"])
def test_an_unrestored_red_refuses_the_next_release_and_says_the_way_past(
        gate, gate_evidence, still_dirty):
    gate._tree_dirty = lambda root: still_dirty
    _result(gate_evidence, "1000")
    refusal = gate._restore_gate(gate_evidence, CHECKOUT)
    assert (refusal["verdict"], refusal["red_stamp"]) == ("refused", "1000")
    assert sorted(refusal["still_dirty"]) == sorted(still_dirty)
    assert refusal["red_failures"] == ["tests/t.py::test_x"]
    assert "quality" in refusal["refused"]


@pytest.mark.parametrize("left", [
    {"root": "/nonexistent/other-tree"},
    {"verdict": "green"},
    {"dirty": ()},
    {"dirty": ("src/rsched/__init__.py",),
     "stages": [stage("fast", exit_code=1, invocation_error="the gate lock was still held")]},
    None,
], ids=["a red over another tree", "a green last", "a red that recorded no diff",
        "a red whose pytest never ran", "no verdict at all"])
def test_a_release_is_allowed_when_no_restore_is_owed(gate, gate_evidence, left):
    if left is not None:
        _result(gate_evidence, "2000", **left)
    assert gate._restore_gate(gate_evidence, CHECKOUT) is None


def test_a_tree_git_cannot_read_is_never_refused_on_inference(gate, gate_evidence):
    _result(gate_evidence, "5000")
    gate._tree_dirty = lambda root: None
    assert gate._restore_gate(gate_evidence, CHECKOUT) is None


def test_the_real_tree_is_readable_or_every_red_would_fall_open():
    assert load_gate()._tree_dirty(CHECKOUT) is not None


def test_a_witnessed_restore_is_recorded_and_stays_cleared(gate, gate_evidence):
    """The marker is the witness: re-dirtying the tree afterwards must not resurrect the red."""
    _result(gate_evidence, "3000", dirty=("does/not/exist.py",))
    assert gate._restore_gate(gate_evidence, CHECKOUT) is None
    assert (gate_evidence / "3000.restored.json").exists()
    gate._tree_dirty = lambda root: ("does/not/exist.py",)
    assert gate._restore_gate(gate_evidence, CHECKOUT) is None


@pytest.mark.parametrize("mode", ["tests", "quality"])
def test_an_attached_red_is_owed_a_restore_too(gate, gate_evidence, mode):
    gate._record_attached(gate_evidence, "6000", CHECKOUT, stage(mode, exit_code=1, failed=["x"]))
    written = json.loads((gate_evidence / "6000.result.json").read_text())
    assert (written["mode"], written["root"], written["verdict"], sorted(written["dirty"])) == (
        mode, str(CHECKOUT), "red", sorted(PINNED))
    assert gate._restore_gate(gate_evidence, CHECKOUT)["red_stamp"] == "6000"


@pytest.mark.parametrize(("later", "owed"), [
    # a green RELEASE closes the window on every red before it; a green tests run does not,
    # because fixing forward is not a restore; and a red-first proof is a red on purpose
    (lambda gate, evidence: _result(evidence, "6200", verdict="green"), False),
    (lambda gate, evidence: gate._record_attached(evidence, "6200", CHECKOUT, stage("tests")),
     True),
    (lambda gate, evidence: gate._record_attached(
        evidence, "6200", CHECKOUT, stage("tests", exit_code=1, failed=["x"]), deliberate=True),
     True),
], ids=["a green release", "a green tests run", "a deliberate red"])
def test_what_comes_after_a_red_clears_it_only_as_a_release(gate, gate_evidence, later,
                                                           owed):
    gate._record_attached(gate_evidence, "6100", CHECKOUT, stage("tests", exit_code=1,
                                                                 failed=["x"]))
    later(gate, gate_evidence)
    refusal = gate._restore_gate(gate_evidence, CHECKOUT)
    assert (refusal or {}).get("red_stamp") == ("6100" if owed else None)


def test_a_deliberate_red_alone_owes_nothing(gate, gate_evidence):
    gate._record_attached(gate_evidence, "6500", CHECKOUT,
                          stage("tests", exit_code=1, failed=["x"]), deliberate=True)
    assert gate._restore_gate(gate_evidence, CHECKOUT) is None


def test_the_way_through_is_one_cheap_call_over_the_restored_tree(gate, gate_evidence):
    """End to end through `main()`: the release is refused with exit 1 and never starts, a
    `quality` call over the restored tree witnesses it, and the re-applied fix may then ship."""
    ran = []
    gate._run_release = lambda *a, **k: ran.append("release") or 0
    gate._quality = lambda root, env, python: stage("quality")
    _result(gate_evidence, "6000")
    assert run_main(gate, str(CHECKOUT), "release") == 1
    assert ran == []

    gate._tree_dirty = lambda root: ()
    assert run_main(gate, str(CHECKOUT), "quality", "--python", sys.executable) == 0
    assert (gate_evidence / "6000.restored.json").exists()

    gate._tree_dirty = lambda root: PINNED
    assert run_main(gate, str(CHECKOUT), "release") == 0
    assert ran == ["release"]
