"""Messages inside a run tree: a child writes to `parent`, a parent to `child:<label>`, and each
reaches the other at its next turn boundary, as one hook row and no ledger item."""

from __future__ import annotations

import json
from pathlib import Path

from helpers import run_context
from rsched.config import ServerConfig
from rsched.engine.actions.outbound import handle_report
from rsched.engine.children import runtree
from rsched.engine.loop import feeds
from rsched.engine.loop.history import replay_messages
from rsched.hooks import model as hooks_model
from rsched.hooks import store
from rsched.messages import channels, inbox
from rsched.runs.transcript import read_events
from runtree_builders import TS, child_ctx, tree_loop, tree_sub


def test_a_runtree_address_is_told_apart_from_a_routine_slug():
    """`parent` is a reserved word and `child:` carries a colon, which no slug may — so the
    report handler can route on the target without a lookup."""
    assert runtree.is_runtree("parent")
    assert runtree.is_runtree("child:F677")
    assert not runtree.is_runtree("self-audit")
    assert not runtree.is_runtree("")


def test_the_parent_of_a_child_is_the_routine_and_of_a_grandchild_its_parents_directory():
    """A depth-1 child's parent drains `<routine>/inbox/`; a deeper child's parent drains its
    own `sub/<n>/inbox/`. The `runs` component is what tells them apart."""
    assert runtree.parent_dir(Path("/h/slug/runs/20261019-010000/sub/2")) == Path("/h/slug")
    assert (runtree.parent_dir(Path("/h/slug/runs/20261019-010000/sub/2/sub/1"))
            == Path("/h/slug/runs/20261019-010000/sub/2"))


def test_a_top_level_run_addressing_parent_is_refused_and_told_what_it_can_address(
        make_routine):
    ctx = run_context(make_routine("rtroot"), TS)
    obs = runtree.send(tree_loop(ctx), target="parent", title="t", detail="d")

    assert obs["delivered"] is False
    assert "no parent" in obs["refused"]
    assert "target: <slug>" in obs["refused"] or "`target: <slug>`" in obs["refused"]


def test_a_sibling_is_refused_and_pointed_at_the_parent(make_routine):
    """A run may not reach a run it does not own, so sibling delivery goes THROUGH the
    parent, the only place the labels exist."""
    parent = run_context(make_routine("rtsib"), TS)
    a = child_ctx(parent, n=1, label="F677")
    b = child_ctx(parent, n=2, label="F723")
    # the SIBLING asks for its brother by label, from its own loop (which has no children)
    obs = runtree.send(tree_loop(a), target="child:F723", title="t", detail="d")

    assert obs["delivered"] is False
    assert "F723" in obs["refused"]
    assert "SIBLING" in obs["refused"]
    assert "parent" in obs["refused"]
    assert b.run_id            # the sibling exists; it is the ADDRESSING that is refused


def test_an_unknown_label_lists_the_children_still_running(make_routine):
    parent = run_context(make_routine("rtlabel"), TS)
    c1 = child_ctx(parent, n=1, label="F677")
    loop = tree_loop(parent, subs=[tree_sub(1, "F677", c1)])

    obs = runtree.send(loop, target="child:nope", title="t", detail="d")

    assert obs["delivered"] is False
    assert "'F677'" in obs["refused"]


def test_a_child_that_already_exited_is_refused_naming_its_handback(make_routine):
    """An exited child takes no further turn boundary, so a message filed for it would be
    one nobody ever reads."""
    parent = run_context(make_routine("rtexited"), TS)
    c1 = child_ctx(parent, n=1, label="F677")
    loop = tree_loop(parent, subs=[tree_sub(1, "F677", c1, done=True)])

    obs = runtree.send(loop, target="child:F677", title="t", detail="d")

    assert obs["delivered"] is False
    assert "already exited" in obs["refused"]
    assert "from-sub-1" in obs["refused"]


def test_a_child_reaches_its_parent_mid_flight(make_routine):
    """A child can speak without exiting: its message lands in the parent's inbox as a hook,
    says it is not the operator, and owes no answer."""
    d = make_routine("rtup")
    parent = run_context(d, TS)
    child = child_ctx(parent, n=1, label="F677")

    obs = runtree.send(tree_loop(child), target="parent", title="brief is wrong",
                       detail="the file the brief names does not exist")

    assert obs["delivered"] is True
    assert obs["addressee"] == "parent"
    assert obs["hook"].startswith("hk-")
    assert "no R id" in obs["note"]
    msgs = list((d / "inbox").glob("msg-*.json"))
    assert len(msgs) == 1
    body = json.loads(msgs[0].read_text())
    assert body["via"] == "hook"
    assert body["hook"] == obs["hook"]
    assert "brief is wrong" in body["text"]
    assert "does not exist" in body["text"]
    assert "not the operator" in body["text"]


def test_a_parent_reaches_a_named_child_after_starting_it(make_routine):
    """The brief is not the parent's only word: a message lands in the CHILD's own inbox
    while it runs."""
    parent = run_context(make_routine("rtdown"), TS)
    child = child_ctx(parent, n=1, label="F677")
    loop = tree_loop(parent, subs=[tree_sub(1, "F677", child)])

    obs = runtree.send(loop, target="child:F677", title="stop at the gate",
                       detail="do not run a release gate; a sibling holds the lock")

    assert obs["delivered"] is True
    assert obs["addressee"] == "child:F677"
    msgs = list((child.routine.dir / "inbox").glob("msg-*.json"))
    assert len(msgs) == 1, "it lands in the CHILD's inbox, which is its own sub/<n>/ dir"
    assert "sibling holds the lock" in json.loads(msgs[0].read_text())["text"]


def test_a_second_send_in_the_same_turn_replaces_its_own_delivery(make_routine):
    """The filename is the hook id, which is the run and turn, so a retry cannot queue a
    second copy."""
    d = make_routine("rtonce")
    parent = run_context(d, TS)
    child = child_ctx(parent, n=1, label="F677")

    runtree.send(tree_loop(child), target="parent", title="t", detail="first")
    runtree.send(tree_loop(child), target="parent", title="t", detail="second")

    msgs = list((d / "inbox").glob("msg-*.json"))
    assert len(msgs) == 1
    assert "second" in json.loads(msgs[0].read_text())["text"]


def test_a_child_drains_its_own_hooks_at_its_turn_boundary(make_routine):
    """A child reads the messages in its own inbox at its turn boundary and consumes them."""
    parent = run_context(make_routine("rtdrain"), TS)
    child = child_ctx(parent, n=1, label="F677")
    inbox.file_message(child.routine.dir, "HOOK FROM parent — stop at the gate",
                       via="hook", name="hk-x-t1")

    loop = tree_loop(child)
    feeds.drain_injections(loop)

    assert len(loop.messages) == 1
    assert "stop at the gate" in loop.messages[0]["content"]
    assert not list((child.routine.dir / "inbox").glob("msg-*.json")), "consumed by rename"


def test_a_child_does_not_eat_freight_addressed_to_the_routine(make_routine):
    """The operator's channels stay the ROOT run's: a child that drained them would eat an
    answer meant for the routine's next run."""
    parent = run_context(make_routine("rtnarrow"), TS)
    child = child_ctx(parent, n=1, label="F677")
    for via in ("web", "report", "oversight", ""):
        inbox.file_message(child.routine.dir, f"not for a child: {via}", via=via)

    loop = tree_loop(child)
    feeds.drain_injections(loop)

    assert loop.messages == []
    assert len(list((child.routine.dir / "inbox").glob("msg-*.json"))) == 4


def test_a_hook_is_not_the_user_talking(make_routine):
    """A message from another run advances neither the user's replies, which the
    create-routine confirmation reads, nor the interventions."""
    parent = run_context(make_routine("rtwho"), TS)
    child = child_ctx(parent, n=1, label="F677")
    inbox.file_message(child.routine.dir, "HOOK FROM parent — x", via="hook", name="hk-x-t1")

    loop = tree_loop(child)
    feeds.drain_injections(loop)

    assert child.user_replies == 0
    assert not channels.user_authored("hook")
    assert "hook" in channels.VIAS


def test_a_hook_is_labelled_a_hook_in_the_prompt_live_and_replayed(make_routine):
    """A run that cannot tell a machine from its operator answers the wrong party, and a replay
    that worded the message differently would re-write the leg to the provider instead of
    re-reading it from its cache: both renderings are the same string."""
    assert channels.injected_lead("hook") == "HOOK (injected mid-run)"
    assert channels.injected_lead("web").startswith("USER MESSAGE")
    assert channels.injected_lead("hook", report=True).startswith("REPORT")
    child = child_ctx(run_context(make_routine("rtreplay"), TS), n=1, label="F677")
    inbox.file_message(child.routine.dir, "HOOK FROM parent — x", via="hook", name="hk-x-t1")
    loop = tree_loop(child)
    feeds.drain_injections(loop)
    events, _ = read_events(child.run_dir / "transcript.jsonl")
    live = loop.messages[0]["content"]
    assert live.startswith("HOOK (injected mid-run):")
    replayed, *_rest = replay_messages(events)
    assert [m["content"] for m in replayed] == [live]


def test_the_hook_is_one_configuration_of_the_same_record(make_routine, tmp_path):
    """A run-tree message adds no field and no store: it is the one hook record with a
    run-tree address, and it cannot hold an action."""
    d = make_routine("rtrow")
    parent = run_context(d, TS)
    parent.server = ServerConfig()
    parent.server.routines_home = tmp_path
    child = child_ctx(parent, n=1, label="F677")
    child.server = parent.server
    (tmp_path / d.name).mkdir(parents=True, exist_ok=True)

    obs = runtree.send(tree_loop(child), target="parent", title="brief is wrong", detail="why")

    rows = store.read_hooks(tmp_path)
    assert len(rows) == 1
    hook = rows[0]
    assert hook.id == obs["hook"]
    assert hook.source == "runtree"
    assert hook.trigger == {"kind": "send"}
    assert hook.addressee == "parent"
    assert hook.delivery == "turn_boundary"
    assert hook.disposition == "settled"
    assert hook.payload["title"] == "brief is wrong"
    assert hook.origin["run_id"] == child.run_id
    assert not hook.holds()
    assert "runtree" in hooks_model.SOURCES


def test_the_report_action_routes_a_runtree_target_without_making_an_item(make_routine,
                                                                         tmp_path):
    """A run-tree message gets no report id: a ledger item is owed an answer by a ROUTINE,
    and both of these runs are gone when the tree ends."""
    d = make_routine("rtitem")
    parent = run_context(d, TS)
    parent.server = ServerConfig()
    parent.server.routines_home = tmp_path
    child = child_ctx(parent, n=1, label="F677")
    child.server = parent.server

    obs = handle_report(tree_loop(child), {"kind": "report", "target": "parent",
                                       "title": "brief is wrong", "detail": "why"})

    assert obs["runtree"] is True
    assert obs["delivered"] is True
    assert "id" not in obs and "report" not in obs
    assert not (tmp_path / ".control" / "reports.jsonl").exists()
