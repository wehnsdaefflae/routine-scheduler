"""What the surface says of the routine's own files: when it runs at all, which phase it records, and
which of its scripts reach past the API. A conversation has no schedule or recipe to speak of."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rsched.config import RoutineConfig
from rsched.fleet import lanes
from rsched.measures import gate_yield, overhead_reading
from rsched.runs import finishline
from rsched.setup.remedies import surface_lines
from rsched.setup.routine import is_conversation, phase_nodes, script_nodes
from rsched.setup.surface import NOTE

# ---- when it runs ----------------------------------------------------------------------------

def test_a_cron_its_lane_overrides_is_mentioned(rig):
    """The file names a time the routine will never fire at. Nothing is broken, so it is ready."""
    lanes.create(rig.server.routines_home, name="Professional · Daily", members=[{"slug": "r"}],
                 cron="30 6 * * *", tz="Europe/Berlin")
    row = rig.row("schedule:cron", cron="0 23 * * *")
    assert row["severity"] == NOTE and "Professional · Daily" in row["why"]
    assert "'0 23 * * *'" in row["effect"] and "'30 6 * * *'" in row["effect"]
    assert (row["fix"]["kind"], row["fix"]["name"]) == ("lane_schedule", "Professional · Daily")
    assert rig.read(cron="0 23 * * *")["verdict"]["ready"] is True
    assert [n["id"] for n in rig.read(cron="")["nodes"]] == []


@pytest.mark.parametrize(("config", "says"), [
    ({}, "nothing on a clock starts this routine"),
    ({"triggers": [{"id": "t-1", "type": "webhook", "cooldown_s": 900}]}, "a trigger"),
    ({"enabled": False}, None),
    ({"cron": "0 7 * * 1"}, None),
])
def test_a_routine_no_clock_starts_is_mentioned(rig, config, says):
    """A sound design for one run on demand, and it looks just like an oversight until it is said.
    A disabled one says already that it does not run."""
    row = rig.row("schedule:none", **{"cron": "", **config})
    assert (row is None) if says is None else (row["severity"] == NOTE and says in row["effect"])


def test_a_routine_past_its_finish_line_is_done_and_offers_nothing(rig):
    """An offer beside it would be to undo a finished job."""
    finishline.save(rig.cfg().dir, {"outcomes": [
        {"text": "the application is submitted", "judge": "you", "status": "met"}]},
        now="2026-09-05T00:00:00+02:00")
    surface = rig.read()
    (row,) = surface["nodes"]
    assert (row["id"], row["severity"], row["fix"]) == ("schedule:goal", NOTE, {})
    assert "fix:" not in surface_lines(surface)[0]


# ---- which phase it is in --------------------------------------------------------------------

PHASES = "## Run flow\ndo it\n\n## Phases\n- steady\n"


@pytest.mark.parametrize(("recipe", "recorded", "finished", "says"), [
    # a stopping condition is scoped by the value under `phase`, and any other key matches none
    (PHASES, '{"lifecycle": "steady"}', False, "lifecycle"),
    (PHASES, '{"phase": "steady", "note": "n"}', True, None),
    (PHASES, None, True, ""),
    # no run has had its chance to record one
    (PHASES, None, False, None),
    ("## Run flow\ndo it\n", None, True, None),
])
def test_a_recipe_with_phases_records_which_one_it_is_in(
        rig, recipe, recorded, finished, says):
    d = rig.cfg().dir
    run = d / "runs" / "20260101-000000"
    run.mkdir(parents=True)
    (d / "state").mkdir()
    (d / "main.md").write_text(recipe, encoding="utf-8")
    if recorded:
        (d / "state" / "phase.json").write_text(recorded, encoding="utf-8")
    if finished:
        (run / "result.md").write_text("done", encoding="utf-8")
    row = rig.row("state:phase")
    if says is None:
        assert row is None
        return
    assert row["severity"] == NOTE and says in row["effect"]
    assert row["fix"] == {"kind": "fix_phase", "expected": "phase"}


# ---- a conversation is none of this ----------------------------------------------------------

def test_a_conversation_is_told_by_the_home_it_lies_in(tmp_path):
    chat = tmp_path / "conversations" / "chat-1"
    chat.mkdir(parents=True)
    server = SimpleNamespace(conversations_home=tmp_path / "conversations")
    assert is_conversation(server, chat) is True
    assert is_conversation(server, tmp_path / "routines" / "nightly") is False
    for without in (SimpleNamespace(), SimpleNamespace(conversations_home=None)):
        assert is_conversation(without, chat) is False


def test_a_folder_that_cannot_be_resolved_is_no_conversation(tmp_path):
    """Taken for one, the routine would lose its rows in silence. The loop raises an error of its
    own kind, which may not escape a surface that only informs."""
    (tmp_path / "conversations").mkdir()
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    server = SimpleNamespace(conversations_home=tmp_path / "conversations",
                             routines_home=tmp_path)
    assert is_conversation(server, loop / "routine") is False
    assert phase_nodes(server, SimpleNamespace(slug="r", dir=loop / "routine",
                                               enabled=True)) == []


def test_a_conversation_is_asked_for_nothing_a_recipe_owes(rig, monkeypatch):
    """Each row asks for itself which of the two this is, so all four are shown for the same
    folder until the folder lies in the conversations' home."""
    monkeypatch.setattr(overhead_reading, "reading", lambda *_a: {"over": True, "median": 0.5})
    monkeypatch.setattr(overhead_reading, "describe", lambda _r: "half of every run")
    monkeypatch.setattr(gate_yield, "reading", lambda _d: {
        "always_unknown": [], "checks": [
            {"id": "inbox", "kind": "pending_inbox", "asked": 9, "slowest": 0.2,
             "last": "one waits"}],
        "never_idle": [
            {"id": "inbox", "kind": "pending_inbox", "asked": 9, "last": "one waits"}]})
    chat = rig.server.routines_home.parent / "conversations" / "chat-1"
    (chat / "runs" / "20260101-000000").mkdir(parents=True)
    (chat / "runs" / "20260101-000000" / "result.md").write_text("done", encoding="utf-8")
    (chat / "main.md").write_text(PHASES, encoding="utf-8")
    held = {"dir": chat, "run_gate": SimpleNamespace(enabled=True, timeout_s=30)}
    assert {n["id"] for n in rig.read(**held)["nodes"]} == {
        "state:phase", "recipe:outcome", "recipe:overhead", "gate:inbox"}
    rig.server.conversations_home = chat.parent
    assert rig.read(**held)["nodes"] == []


# ---- its scripts -----------------------------------------------------------------------------

def test_a_script_past_the_api_gets_a_way_out_and_a_declared_one_only_a_mention(tmp_path):
    """Such an import works until the release that moves it. Working on the scheduler's own source
    is a deliberate exception, shown as that."""
    (tmp_path / "scripts").mkdir()
    internal = "from rsched.config.base import DEFAULT_RULES\n"
    for name, uses, body in (("audit", "", internal),
                             ("candidate", "uses: scheduler-source\n", internal),
                             ("proper", "uses: rsched-api\n", "from rsched.api import TASK\n"),
                             ("plain", "", "import json\n")):
        (tmp_path / "scripts" / f"{name}.py").write_text(
            f'"""{name} — t.\n\n{uses}"""\n{body}', encoding="utf-8")
    rows = {row["id"]: row for row in script_nodes(RoutineConfig(slug="r", dir=tmp_path))}
    assert set(rows) == {"script:audit", "script:candidate"}
    assert {row["severity"] for row in rows.values()} == {NOTE}
    assert "`rsched.api` offers DEFAULT_RULES" in rows["script:audit"]["why"]
    assert rows["script:audit"]["fix"] == {"kind": "use_api", "name": "audit",
                                           "expected": "uses: rsched-api"}
    assert not rows["script:candidate"].get("fix")
