"""What the SENDER of a run-tree message is told: delivered and to whom, refused and why, or not
delivered because the write failed."""

from __future__ import annotations

from helpers import run_context
from rsched.config import ServerConfig
from rsched.engine.children import runtree
from rsched.engine.observations.reports import report
from runtree_builders import TS, child_ctx, tree_loop, tree_sub


def test_a_delivered_hook_to_the_parent_is_not_reported_as_a_failed_report(make_routine,
                                                                          tmp_path):
    """A message has no report id, which must not read as a report the ledger failed to
    write."""
    d = make_routine("rtobs")
    parent = run_context(d, TS)
    parent.server = ServerConfig()
    parent.server.routines_home = tmp_path
    child = child_ctx(parent, n=1, label="F677")
    child.server = parent.server

    obs = runtree.send(tree_loop(child), target="parent", title="brief is wrong", detail="why")
    line = report(obs)

    assert obs["delivered"] is True
    assert line is not None
    assert "I/O error" not in line
    assert "not filed" not in line
    assert obs["hook"] in line
    assert "parent" in line


def test_a_delivered_hook_to_a_child_names_the_child_it_reached(make_routine, tmp_path):
    """The addressee is in the line, so a parent of several children can tell which one it
    reached."""
    d = make_routine("rtobs2")
    parent = run_context(d, TS)
    parent.server = ServerConfig()
    parent.server.routines_home = tmp_path
    child = child_ctx(parent, n=1, label="D202")
    child.server = parent.server
    loop = tree_loop(parent, subs=[tree_sub(1, "D202", child)])

    obs = runtree.send(loop, target="child:D202", title="stop", detail="rebase first")
    line = report(obs)

    assert obs["delivered"] is True
    assert line is not None
    assert "I/O error" not in line
    assert "child:D202" in line


def test_a_refused_hook_says_why_instead_of_blaming_the_log(make_routine, tmp_path):
    """A refusal (an unknown label, an exited child, a sibling, a top-level run addressing
    `parent`) is a reason the sender can act on. Worded as a disk error it would teach a
    retry that cannot work."""
    d = make_routine("rtref")
    ctx = run_context(d, TS)
    ctx.server = ServerConfig()
    ctx.server.routines_home = tmp_path

    obs = runtree.send(tree_loop(ctx), target="child:nosuch", title="t", detail="d")
    line = report(obs)

    assert obs["delivered"] is False
    assert obs["refused"]
    assert line is not None
    assert "I/O error" not in line
    assert "could NOT write" not in line
    assert obs["refused"] in line


def test_a_genuine_write_failure_still_says_nothing_was_delivered(make_routine, tmp_path,
                                                                  monkeypatch):
    """When the inbox write really does raise, the sender is told nothing was delivered."""
    d = make_routine("rtfail")
    parent = run_context(d, TS)
    parent.server = ServerConfig()
    parent.server.routines_home = tmp_path
    child = child_ctx(parent, n=1, label="F677")
    child.server = parent.server

    def _boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr("rsched.messages.inbox.file_message", _boom)
    obs = runtree.send(tree_loop(child), target="parent", title="t", detail="d")
    line = report(obs)

    assert obs["delivered"] is False
    assert not obs.get("refused")
    assert line is not None
    assert "not delivered" in line
    assert "I/O error" in line
