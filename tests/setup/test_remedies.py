"""The surface in words, for the readers with no panel to click: `rsched validate`, which fails on a
row that blocks, and the note a run boots with. Every gap says what settles it."""

from __future__ import annotations

from string import Formatter
from types import SimpleNamespace

import pytest
import yaml

from helpers import declare_outcome
from rsched.cli import main
from rsched.engine.loop import boot
from rsched.setup import remedies
from rsched.setup.remedies import REMEDIES, surface_lines
from rsched.setup.surface import BLOCKS, BOOT_SEVERITIES, INTERRUPTS, NOTE
from surface_builders import SurfaceRig, library_doc


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return SurfaceRig(tmp_path, monkeypatch)


def test_the_gaps_are_said_worst_first(rig):
    rig.util("poster", secrets="GONE_TOKEN")
    rig.doc("rules", "status-page", expects={"fs-write": ["*"]})
    lines = surface_lines(rig.read(rules=["status-page"], cron="",
                                   capabilities={"utils": ["poster"]}))
    assert [line.split()[0] for line in lines] == ["FAIL", "WARN", "NOTE", "NOTE"]
    assert "GONE_TOKEN" in lines[0]


def test_each_gap_names_what_would_settle_it(rig):
    """The folder a util only reads asks for no more than reading: a remedy that handed out write
    access would widen what it reports on."""
    rig.util("reader", fs="ro /srv/data")
    rig.doc("rules", "publishes", expects={"connection": ["google"]})
    rig.doc("permissions", "shell", requires={"actions": ["shell"]})
    held = {"rules": ["publishes"], "permissions": ["shell"],
            "capabilities": {"actions": [], "utils": ["reader", "ghost"]}}
    fixes = {n["id"]: n["fix"] for n in rig.read(**held)["nodes"] if n["fix"]}
    assert fixes.pop("util:reader", None) is not None     # reserved by nothing it holds
    assert fixes == {
        "util:ghost": {"kind": "install_util", "name": "ghost"},
        "fs-read:/srv/data": {"kind": "add_root", "mode": "read", "path": "/srv/data"},
        "connection:google": {"kind": "bind_connection", "provider": "google"},
        "permission:shell": {"kind": "switch_on", "entity": "shell", "missing": ["shell"]}}


def test_a_need_that_is_met_offers_nothing(rig):
    """A thing to click on a satisfied row invites clicking to check what is already true."""
    rig.util("signal", fs="roots, rw /srv/signal-sessions")
    rig.doc("permissions", "personal-messaging", requires={"utils": ["signal"]})
    surface = rig.read(permissions=["personal-messaging"], capabilities={"utils": ["signal"]},
                       fs_write_roots=["/srv/signal-sessions"])
    assert surface["nodes"] and [n["id"] for n in surface["nodes"] if n["fix"]] == []


@pytest.mark.parametrize(("permission", "capabilities", "says", "never"), [
    ("reserving-shell", {"actions": []}, ["switch on shell"], "drop"),
    (None, {"utils": ["discord"]},
     ["hold a conduct doc that requires it", "or drop it from this routine's capabilities"],
     "only a run"),
    # a person cannot write a util, so the half that can be done comes first
    (None, {"utils": ["ghost"]}, ["drop ghost from this routine's capabilities",
                                  "only a run writes a util"], "stop holding"),
    ("reserving-ghost", {"utils": ["ghost"]}, ["stop holding reserving-ghost"], "drop ghost"),
])
def test_a_remedy_is_an_act_its_reader_can_perform(rig, permission, capabilities, says, never):
    rig.util("discord")
    rig.doc("permissions", "reserving-shell", requires={"actions": ["shell"]})
    rig.doc("permissions", "reserving-ghost", requires={"utils": ["ghost"]})
    line = surface_lines(rig.read(permissions=[permission] if permission else [],
                                  capabilities={"actions": [], "utils": [], **capabilities}))[0]
    fix = line.split("fix: ")[1]
    assert fix.startswith(says[0]) and all(part in fix for part in says) and never not in fix


def test_every_parameter_a_remedy_names_is_one_a_fix_can_carry():
    named = {field for template in REMEDIES.values()
             for _, field, _, _ in Formatter().parse(template) if field is not None}
    assert named == set(remedies._PARAMS)


def test_a_remedy_says_less_rather_than_raising(monkeypatch):
    """It is prose with no type to check it, read out in front of a run: whatever a template names
    or a row leaves out may cost a thinner sentence and never the run."""
    monkeypatch.setitem(REMEDIES, "add_secret", "add {name} through {nobody_declared_this}")
    assert remedies._remedy({"kind": "add_secret", "name": "FOO"}) == "add FOO through "
    assert remedies._remedy({"kind": "add_root", "mode": "write"}) == (
        "grant this routine a write root")
    assert remedies._remedy({"kind": "no_such_kind"}) == remedies._remedy({}) == ""


# ---- rsched validate -------------------------------------------------------------------------

def test_validate_fails_on_a_row_that_blocks_and_on_no_other(cli_server, make_routine, capsys):
    """A run would meet the one as a refused call. The rest may be just what somebody intended, and
    a check that failed over them would be switched off."""
    cli_server.rules_home.mkdir(parents=True, exist_ok=True)
    library_doc(cli_server, "rules", "publishes", expects={"connection": ["google"]})
    declare_outcome(routine := make_routine(slug="r"))
    path = routine / "routine.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8")) | {"rules": ["publishes"]}
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert main(["validate", "r"]) == 0
    said = capsys.readouterr().out
    assert "WARN  connection:google" in said and "FAIL" not in said
    path.write_text(yaml.safe_dump(config | {"capabilities": {"utils": ["ghost"]}}),
                    encoding="utf-8")
    assert main(["validate", "r"]) == 1
    assert "FAIL  util:ghost" in capsys.readouterr().out


# ---- the note a run boots with ---------------------------------------------------------------

def _boot(server, cfg, *, depth: int = 0) -> tuple[list[dict], list[tuple]]:
    """What the run is told before its first turn, and what its transcript records."""
    events: list[tuple] = []
    loop = SimpleNamespace(messages=[], ctx=SimpleNamespace(
        depth=depth, server=server, routine=cfg,
        transcript=SimpleNamespace(event=lambda *e: events.append(e))))
    boot._setup_gap_note(loop)
    return loop.messages, events


def test_a_run_learns_its_gaps_before_its_first_turn(rig):
    """Or it plans around a capability it does not have, and fails at turn nine. With nothing to
    say it is told nothing, since a note at every boot is one to skip. A child inherits its
    parent's resources and not the config, so there the note would be wrong."""
    rig.util("poster", secrets="GONE_TOKEN")
    cfg = rig.cfg(capabilities={"utils": ["poster"]})
    (message,), events = _boot(rig.server, cfg)
    assert message["content"].startswith("ENGINE NOTE:") and "GONE_TOKEN" in message["content"]
    assert [kind for kind, _ in events] == ["user_injection"]
    assert _boot(rig.server, rig.cfg()) == _boot(rig.server, cfg, depth=1) == ([], [])


def test_a_broken_library_costs_the_note_and_not_the_run(rig):
    assert _boot(SimpleNamespace(), rig.cfg()) == ([], [])


def test_a_run_is_told_only_what_it_can_act_on():
    """A note is for the user: a schedule its lane overrides is nothing a run can plan around."""
    surface = {"nodes": [{"id": i, "severity": severity, "why": "w", "effect": ""}
                         for i, severity in (("a", BLOCKS), ("b", INTERRUPTS), ("c", NOTE))]}
    assert [line.split()[1] for line in surface_lines(surface)] == ["a:", "b:", "c:"]
    assert [line.split()[1] for line in surface_lines(surface, BOOT_SEVERITIES)] == ["a:", "b:"]
