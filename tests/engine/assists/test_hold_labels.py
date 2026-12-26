"""A rule assist's hold spends a turn, so the run is asked what it bought: one of the four labels a
reminder uses, sent back on `remind_feedback`, counted once per hold in the assist's own tally, and
shown in the cautions table where a trigger's precision is reviewed."""

import json
from types import SimpleNamespace

import pytest

from assist_builders import TS, assist_rule, declared, grant_write_root, hold_rule
from helpers import server_for, set_capabilities, tmp_server
from rsched.engine.assists import holdlabels
from rsched.engine.assists.state import AssistState
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.holds import assist_hold, reminder_hold
from rsched.measures.health_cautions import cautions
from rsched.reminders import assist_stats
from rsched.reminders.store import LABELS, STAT_FIELDS
from rsched.runs.transcript import read_events
from scripted_endpoint import finish, write_file

KEY = "git-checkpoint/before-the-first-repo-edit"


@pytest.fixture
def owing(tmp_path):
    """A loop that owes one label, for one hold of `KEY`."""
    (tmp_path / "state").mkdir()
    return SimpleNamespace(assists=AssistState(owed={KEY: 1}),
                           ctx=SimpleNamespace(routine=SimpleNamespace(dir=tmp_path)))


def _reminder_path(_loop, _feedback):
    return "reminder path"


def test_an_assist_key_goes_to_the_assist_tally_and_a_reminder_id_does_not(owing, tmp_path):
    """The shape of the id routes it: an assist key carries `/`, which a reminder id cannot."""
    note = holdlabels.apply(owing, {"id": KEY, "label": "would_have"}, _reminder_path)
    assert KEY in note and "labelled would_have" in note
    assert assist_stats.read(tmp_path)[KEY]["would_have"] == 1
    assert holdlabels.apply(owing, {"id": "rem-mv", "label": "did"},
                            _reminder_path) == "reminder path"


def test_a_label_answers_one_hold_once(owing, tmp_path):
    """A label with no hold behind it is evidence about nothing."""
    holdlabels.apply(owing, {"id": KEY, "label": "would_have"}, _reminder_path)
    second = holdlabels.apply(owing, {"id": KEY, "label": "could_not"}, _reminder_path)
    assert "no hold of" in second and "once" in second
    assert assist_stats.read(tmp_path)[KEY]["could_not"] == 0


def test_the_tally_keeps_the_same_stat_fields_a_reminder_does(tmp_path):
    """One vocabulary for both layers: the table and the prune check read the fires and the
    four labels."""
    (tmp_path / "state").mkdir()
    assist_stats.record(tmp_path, KEY, "fires")
    got = assist_stats.read(tmp_path)[KEY]
    assert sorted(got) == sorted(STAT_FIELDS)
    assert got["fires"] == 1 and all(got[lbl] == 0 for lbl in LABELS)


def test_a_count_that_does_not_parse_never_fails_the_turn(tmp_path):
    """The tally is best-effort: a hand-broken count starts again from nothing."""
    assist = declared("fix-the-cause", "repeated-failure", "change route")
    path = assist_stats.state_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({assist.key: "many"}), encoding="utf-8")
    assert [assist_stats.record_fire(tmp_path, assist) for _ in range(2)] == [1, 2]


def test_the_cautions_table_carries_the_four_labels_per_assist(tmp_path):
    """Fires alone give nothing to review a trigger's precision against."""
    server = tmp_server(tmp_path)
    routine_dir = server.routines_home / "r"
    (routine_dir / "state").mkdir(parents=True)
    assist_stats.write(routine_dir, {KEY: {"fires": 31, "could_not": 2, "would_have": 7,
                                           "did": 1, "didnt": 0}})
    [row] = [r for r in cautions(server, routine_dir)["assists"] if r["key"] == KEY]
    assert row["fires"] == 31
    assert {lbl: row["stats"][lbl] for lbl in LABELS} == {"could_not": 2, "would_have": 7,
                                                         "did": 1, "didnt": 0}


def test_the_hold_asks_for_the_label_and_offers_the_way_on():
    """The hold is the turn the run re-decides the action on, so its wording is where a label can
    be asked for, with the glosses a reminder's hold gives."""
    text = assist_hold({"action": "write_file path=/repo/x", "assists": [KEY],
                        "lines": ["[RULE git-checkpoint — a tree with uncommitted work] commit"]})
    assert "ACTION HELD — it did NOT run." in text
    assert "emit the SAME action again" in text
    assert "remind_feedback" in text and KEY in text
    glosses = [line for line in text.splitlines() if "The labels: could_not" in line]
    assert glosses and all(label in glosses[0] for label in LABELS)
    gloss = glosses[0].split("The labels:")[1].split(" Without them")[0]
    assert gloss in reminder_hold({"action": "a", "reminders": []})


def test_a_held_run_labels_the_hold_and_the_label_lands_in_the_tally(make_routine, scripted):
    """End to end: the label rides the re-sent action, is counted under the assist's key, and
    shows in the table."""
    d = make_routine(slug="assistl")
    server = server_for(d)
    assist_rule(server, "git-checkpoint", "pre-action", "uncheckpointed-repo-write",
                "commit a checkpoint before the first edit",
                assist_id="before-the-first-repo-edit")
    hold_rule(d, ["git-checkpoint"])
    set_capabilities(d, reminders="local")   # the label rides `remind_feedback`'s own channel
    repo = d.parent.parent / "project"
    (repo / ".git").mkdir(parents=True)
    grant_write_root(d, repo)
    held = write_file(str(repo / "auth.py"), content="changed")
    scripted([held, {**held, "remind_feedback": {"id": KEY, "label": "would_have"}}, finish()])
    status, run_dir = run_routine(d, server, run_ts=TS)
    assert status == "ok"
    events, _ = read_events(run_dir / "transcript.jsonl")
    holds = [e["payload"]["assists"] for e in events if e["type"] == "observation"
             and e["payload"].get("kind") == "assist_hold"]
    assert holds == [[KEY]]
    assert assist_stats.read(d)[KEY] == {"fires": 1, "could_not": 0, "would_have": 1, "did": 0,
                                         "didnt": 0}
    [row] = [r for r in cautions(server, d)["assists"] if r["key"] == KEY]
    assert row["stats"]["would_have"] == 1 and row["fires"] == 1
