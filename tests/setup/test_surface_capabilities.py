"""A capability that is on with nothing asking for it is worth a mention and breaks nothing; one that
names no util at all blocks. Each is said once."""

from __future__ import annotations

import pytest

from rsched.permissions.capabilities import floor_capabilities
from rsched.permissions.declarations import read_library_requires
from rsched.setup.nodes import one_row_per_entity
from rsched.setup.surface import BLOCKS, NOTE
from surface_builders import SurfaceRig


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return SurfaceRig(tmp_path, monkeypatch)


def test_a_reserved_util_no_held_permission_asks_for_is_mentioned(rig):
    """A file edited by hand can carry one with no conduct behind it: the floor binds what the page
    saves, and enforcement never reads prose. The routine can call it, so it is ready."""
    rig.util("discord")
    rig.doc("permissions", "messaging-discord", requires={"utils": ["discord"]})
    on = {"capabilities": {"utils": ["discord"]}}
    row = rig.row("util:discord", **on)
    assert row["severity"] == NOTE and "no held conduct doc requires it" in row["why"]
    assert row["fix"] == {"kind": "cover_or_drop", "entity": "util:discord"}
    assert rig.read(**on)["verdict"]["ready"] is True
    assert rig.row("util:discord", permissions=["messaging-discord"], **on) is None


def test_an_action_nobody_asks_for_is_mentioned_too(rig):
    """The permission it belongs to covers it, though the library's copy may never have said so."""
    on = {"capabilities": {"actions": ["write_util"]}}
    assert rig.row("action:write_util", **on)["severity"] == NOTE
    assert rig.row("action:write_util", permissions=["util-authoring"], **on) is None


def test_a_routine_that_may_rewrite_itself_always_says_so(rig):
    """It is set up as intended, and the one capability whose effect is the routine itself. A
    folder it may write implies nothing about its recipe."""
    row = rig.row("action:write_recipe", capabilities={"actions": ["write_recipe"]})
    assert (row["severity"], row["state"], row["fix"]) == (NOTE, "on", {})
    assert "own instructions" in row["why"]
    own = str(rig.cfg().dir)
    assert rig.row("action:write_recipe", fs_write_roots=[own]) is None


def test_an_absent_util_a_permission_requires_names_the_permission(rig):
    """Dropping the util settles nothing: the save that drops it puts it straight back for the
    permission. What can be done is to stop holding that."""
    rig.doc("permissions", "messaging-discord", requires={"utils": ["ghost"]})
    row = rig.row("util:ghost", permissions=["messaging-discord"],
                  capabilities={"utils": ["ghost"]})
    assert row["severity"] == BLOCKS and row["source"] == {"doc": "messaging-discord"}
    assert row["fix"] == {"kind": "install_util", "name": "ghost", "doc": "messaging-discord"}


# ---- one row per entity ----------------------------------------------------------------------

def test_two_checks_that_reach_one_entity_make_one_row(rig):
    """A routine that may rewrite itself is also one no held permission asks for."""
    surface = rig.read(capabilities={"actions": ["write_recipe"]})
    assert [n["id"] for n in surface["nodes"]].count("action:write_recipe") == 1


@pytest.mark.parametrize(("kept", "other"), [
    # an offer to undo what somebody chose is wrong, whichever check ran first
    ({"severity": NOTE, "state": "on", "fix": {}},
     {"severity": NOTE, "state": "uncovered", "fix": {"kind": "cover_or_drop"}}),
    ({"severity": BLOCKS, "state": "absent", "fix": {"kind": "install_util"}},
     {"severity": NOTE, "state": "uncovered", "fix": {}}),
], ids=["deliberate", "worst"])
def test_the_row_that_stands_does_not_depend_on_the_order(kept, other):
    rows = [{"id": "x", **kept}, {"id": "x", **other}]
    assert one_row_per_entity(rows) == one_row_per_entity(rows[::-1]) == [rows[0]]


def test_a_capability_granted_twice_is_stored_and_said_once(rig):
    """The same request answered in several runs appends each time. The page reads these lists by
    eye, so the order they were first granted in stays."""
    for slug, requires in (("util-authoring", {"actions": ["write_util"]}),
                           ("messaging", {"utils": ["signal", "discord"]})):
        rig.doc("permissions", slug, requires=requires)
    floored = floor_capabilities(
        ["util-authoring", "messaging"], read_library_requires(rig.server.permissions_home),
        {"actions": ["write_util"] * 2, "utils": ["signal", "discord", "signal", "discord"]})
    assert (floored["actions"], floored["utils"]) == (["write_util"], ["signal", "discord"])
    rig.util("browser-session")
    surface = rig.read(capabilities={"utils": ["browser-session"] * 3})
    assert [n["id"] for n in surface["nodes"]] == ["util:browser-session"]
