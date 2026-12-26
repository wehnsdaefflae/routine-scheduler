"""What a routine's permissions, rules and utils need of it before they work: the folders, secrets,
machines and accounts it lacks, each with what lacking it costs."""

from __future__ import annotations

from pathlib import Path

import pytest

from rsched.permissions import declarations
from rsched.setup.remedies import surface_lines
from rsched.setup.surface import BLOCKS, INTERRUPTS, NOTE
from surface_builders import SurfaceRig


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return SurfaceRig(tmp_path, monkeypatch)


def test_a_routine_with_nothing_left_to_do_is_ready_and_says_nothing(rig):
    surface = rig.read()
    assert surface["verdict"]["ready"] is True and surface_lines(surface) == []


def test_a_util_that_cannot_reach_its_own_store_blocks(rig):
    """A messenger's session folder is the credential itself: without it the util cannot run at
    all, whatever else was granted."""
    rig.util("signal", fs="roots, rw /srv/signal-sessions")
    held = {"capabilities": {"utils": ["signal"]}}
    row = rig.row("fs-write:/srv/signal-sessions", **held)
    assert row["severity"] == BLOCKS and "cannot reach it" in row["effect"]
    assert rig.read(**held)["verdict"]["ready"] is False
    row = rig.row("fs-write:/srv/signal-sessions", **held,
                  fs_write_roots=["/srv/signal-sessions"])
    assert row["severity"] == "ok"


def test_a_folder_named_by_a_variable_nobody_set_is_no_gap(rig, monkeypatch):
    """A util declares both the variable and its default, and only one of them is a place."""
    monkeypatch.delenv("NOT_SET_ANYWHERE", raising=False)
    rig.util("sig", fs="rw $NOT_SET_ANYWHERE, rw /srv/store")
    surface = rig.read(capabilities={"utils": ["sig"]}, fs_write_roots=["/srv/store"])
    assert [n["id"] for n in surface["nodes"] if "$" in n["id"]] == []
    assert surface["verdict"]["ready"] is True


@pytest.mark.parametrize(("stored", "grants", "severity", "costs"), [
    (True, {}, INTERRUPTS, "stops the run to ask"),
    (True, {"secret:FOO_TOKEN": False}, NOTE, "declined it forever"),
    (True, {"secret:FOO_TOKEN": True}, "ok", ""),
    (False, {}, BLOCKS, ""),
])
def test_a_secret_says_what_its_state_will_cost(
        rig, monkeypatch, stored, grants, severity, costs):
    if stored:
        monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {"FOO_TOKEN": "x"})
    rig.util("poster", secrets="FOO_TOKEN")
    row = rig.row("secret:FOO_TOKEN", capabilities={"utils": ["poster"]}, grants=grants)
    assert row["severity"] == severity and costs in row["effect"]


def test_a_secret_nobody_has_to_store_is_no_gap(rig):
    """An optional one is withheld by design, and a machine's comes from its binding. Rows that
    never matter teach the reader to pass over the panel."""
    rig.util("tg", secrets="TELEGRAM_2FA_PASSWORD?")
    rig.util("remote", secrets="RSCHED_MACHINES, RSCHED_MACHINE_KEYS")
    surface = rig.read(capabilities={"utils": ["tg", "remote"]})
    assert [n["id"] for n in surface["nodes"] if n["id"].startswith("secret:")] == []


def test_a_secret_needed_further_down_names_the_util_that_was_granted(rig):
    """Not the one that declares it, which the user never chose."""
    rig.util("leaf", secrets="LEAF_TOKEN")
    rig.util("top", calls="leaf")
    row = rig.row("secret:LEAF_TOKEN", capabilities={"utils": ["top"]})
    assert row["why"] == "needed by top"


# ---- what a permission requires and a rule expects -------------------------------------------

def test_a_permission_whose_capability_is_off_blocks(rig):
    """What a run may do is read from its capabilities alone, so every call the permission teaches
    would be refused."""
    rig.util("discord")
    rig.doc("permissions", "messaging-discord", requires={"utils": ["discord"]})
    row = rig.row("permission:messaging-discord", permissions=["messaging-discord"])
    assert row["severity"] == BLOCKS and "util:discord" in row["effect"]


@pytest.mark.parametrize(("requires", "granted", "short"), [
    ("signal", ["signal:read"], False), ("mailer:send", ["mailer"], False),
    ("mailer:send", [], True)])
def test_a_grant_narrower_or_wider_than_its_permission_is_no_shortfall(
        rig, requires, granted, short):
    """One verb of a reserved util is a deliberate narrowing, and a whole util covers each verb.
    Reported, it would ask for more access than somebody chose to give."""
    rig.doc("permissions", "messaging", requires={"utils": [requires]})
    row = rig.row("permission:messaging", permissions=["messaging"],
                  capabilities={"actions": [], "utils": granted})
    assert (row is not None and f"util:{requires}" in row["effect"]) is short


def test_what_a_rule_expects_never_blocks(rig):
    rig.doc("rules", "status-page", expects={"fs-write": ["*"]})
    surface = rig.read(rules=["status-page"])
    assert [(n["id"], n["severity"]) for n in surface["nodes"]] == [("fs-write:*", INTERRUPTS)]
    assert surface["verdict"]["blocks"] == 0


def test_a_folder_expected_under_home_is_met_by_that_folder(rig):
    """A document for every instance can only write `~`, and a routine's folders are stored in
    full."""
    rig.doc("permissions", "kit", requires={}, expects={"fs-read": ["~/kit"]})
    kit = Path.home() / "kit"
    row = rig.row(f"fs-read:{kit}", permissions=["kit"], fs_read_roots=[str(kit)])
    assert row["severity"] == "ok"


def test_an_expected_machine_is_met_by_any_that_is_bound(rig):
    rig.util("remote")
    rig.doc("permissions", "remote-machines", requires={"utils": ["remote"]},
            expects={"machine": ["*"]})
    held = {"permissions": ["remote-machines"], "capabilities": {"utils": ["remote"]}}
    row = rig.row("machine:*", **held)
    assert row["severity"] == INTERRUPTS and "no machine is bound" in row["effect"]
    assert rig.row("machine:*", **held, machines=["gpu-box"])["severity"] == "ok"


def test_what_documents_expect_is_parsed_once_per_change_of_the_library(rig, monkeypatch):
    """Every surface joins it, and showing whom a change affects reads each holder's twice."""
    rig.doc("rules", "hub", expects={"fs-write": ["*"]})
    parses: list[Path] = []
    real = declarations.read_library_expects
    monkeypatch.setattr(declarations, "read_library_expects",
                        lambda home: (parses.append(home), real(home))[1])
    for _ in range(3):
        assert rig.row("fs-write:*", rules=["hub"])["state"] == "missing"
    assert sorted(parses) == sorted([rig.server.permissions_home, rig.server.rules_home])
