"""The THIN half of the offline gate replay (`cli/gate_replay.py`) — the only part that reads a
routine's archived runs, pinned hermetically: `cli_server` points every holder's
`load_server_config` at tmp homes and `make_routine` builds the routine under them, so nothing
here reads the live instance (which `tests/support/production_guard` forbids outright).
"""

from __future__ import annotations

import gzip
import json
from types import SimpleNamespace

from rsched.cli import gate_replay as cg
from rsched.cli import instance
from rsched.reminders import store


def _args(routine: str, **over):
    return SimpleNamespace(**({"routine": routine, "runs": 20, "regex": [], "rule": [], "json": False}
                              | over))


def _transcript(routine_dir, ts: str, events: list[dict], *, gz: bool = False) -> None:
    run = routine_dir / "runs" / ts
    run.mkdir(parents=True)
    body = "".join(json.dumps(e) + "\n" for e in events).encode()
    if gz:
        (run / "transcript.jsonl.gz").write_bytes(gzip.compress(body))
    else:
        (run / "transcript.jsonl").write_bytes(body)


def _pushing(turn: int = 1) -> list[dict]:
    return [
        {"type": "assistant_action", "turn": turn,
         "payload": {"kind": "util", "name": "git", "args": ["push"], "say": "pushing"}},
        {"type": "observation", "payload": {"kind": "util", "name": "git", "exit": 0,
                                            "stdout": "pushed"}},
    ]


def _stage(routine_dir, name: str, outputs: str) -> None:
    stages = routine_dir / "stages"
    stages.mkdir(exist_ok=True)
    (stages / f"{name}.md").write_text(f"---\n{outputs}---\n\n# Step: {name} — a stage\n",
                                       encoding="utf-8")


# ---- which runs are replayed ----------------------------------------------------------------


def test_the_newest_runs_are_replayed_oldest_first(make_routine):
    d = make_routine(slug="replay-window")
    for ts in ("20260101-000000", "20260102-000000", "20260103-000000"):
        _transcript(d, ts, _pushing())
    assert [p.parent.name for p in cg.transcripts(d, 2)] == ["20260102-000000",
                                                             "20260103-000000"]
    assert len(cg.transcripts(d, 0)) == 3          # 0 means every retained run
    assert cg.transcripts(d / "nope", 5) == []


def test_a_rotated_transcript_is_replayed_like_a_plain_one(make_routine):
    """Retention gzips the older transcripts, so a window of runs that skipped them would
    silently shrink to whatever has not been compressed yet."""
    d = make_routine(slug="replay-rotated")
    _transcript(d, "20260101-000000", _pushing(), gz=True)
    doc = cg.replay_routine(d, reminders=cg.candidates(["^util:git push"]))
    assert doc["totals"]["turns"] == 1
    assert doc["totals"]["reminders"][0]["holds"] == 1


# ---- the definitions replayed ---------------------------------------------------------------


def test_a_candidate_pattern_is_replayed_without_being_curated_anywhere():
    [action, prose] = cg.candidates(["^util:git push", "prose=force push"])
    assert action.kind == "action" and action.regex == "^util:git push"
    assert prose.kind == "prose" and prose.regex == "force push"
    assert action.id.startswith("candidate:")


def test_an_unreadable_candidate_kind_falls_back_to_the_holding_kind():
    """`store.read_kind`'s leniency, inherited rather than re-decided here."""
    [one] = cg.candidates(["nonsense=x"])
    assert one.kind == store.DEFAULT_KIND


def test_every_stages_declared_outputs_are_collected_with_their_stage(make_routine):
    d = make_routine(slug="replay-stages")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n")
    _stage(d, "sweep", "outputs:\n  - check: script\n    name: check_sweep\n")
    _stage(d, "plain", "title: declares nothing\n")
    found = cg.declared_checks(d)
    assert {(c["stage"], c["check"]) for c in found} == {
        ("publish", "written_this_run"), ("sweep", "script")}


# ---- the report over several runs ------------------------------------------------------------


def test_the_totals_sum_fires_and_holds_and_count_the_runs_a_pattern_touched(make_routine):
    d = make_routine(slug="replay-totals")
    _transcript(d, "20260101-000000", _pushing())
    _transcript(d, "20260102-000000", [*_pushing(1), *_pushing(2)])
    _transcript(d, "20260103-000000", [
        {"type": "assistant_action", "turn": 1,
         "payload": {"kind": "write_file", "path": "a.md"}},
        {"type": "observation", "payload": {"kind": "write_file", "path": "a.md",
                                            "bytes": 4}}])
    doc = cg.replay_routine(d, reminders=cg.candidates(["^util:git push"]))
    agg = doc["totals"]
    assert agg["runs"] == 3 and agg["turns"] == 4
    [row] = agg["reminders"]
    assert row["fires"] == 3            # two in the middle run, one in the first
    assert row["holds"] == 2            # once per run, the live hold budget
    assert row["runs"] == 2             # the run it never fired in is counted, not folded in


def test_the_declared_checks_are_verdicted_per_run_and_counted(make_routine):
    d = make_routine(slug="replay-checks")
    _stage(d, "publish", "outputs:\n  - path: state/signal.json\n    check: written_this_run\n")
    _transcript(d, "20260101-000000", [
        {"type": "assistant_action", "turn": 1,
         "payload": {"kind": "write_file", "path": "state/signal.json"}},
        {"type": "observation", "payload": {"kind": "write_file",
                                            "path": "state/signal.json", "bytes": 4}}])
    _transcript(d, "20260102-000000", _pushing())
    doc = cg.replay_routine(d, checks=cg.declared_checks(d))
    assert doc["totals"]["check_verdicts"] == {"passed": 1, "refuted": 1}


def test_the_lines_name_the_run_and_turn_a_hold_would_have_cost(make_routine):
    d = make_routine(slug="replay-lines")
    _transcript(d, "20260101-000000", _pushing(3))
    doc = cg.replay_routine(d, reminders=cg.candidates(["^util:git push"]))
    out = cg.lines(doc)
    assert out[0].startswith("replay-lines: 1 runs, 1 turns replayed")
    assert any("1 would have held" in line for line in out)
    assert any("hold on turn 3: util:git push" in line for line in out)


# ---- the command ----------------------------------------------------------------------------


def test_the_command_prints_the_report_for_a_routine(cli_server, make_routine, capsys):
    d = make_routine(slug="replay-cmd")
    _transcript(d, "20260101-000000", _pushing())
    assert cg.cmd_gate_replay(_args("replay-cmd", regex=["^util:git push"])) == 0
    out = capsys.readouterr().out
    assert "replay-cmd: 1 runs, 1 turns replayed" in out
    assert "1 would have held" in out


def test_the_command_answers_json_when_asked(cli_server, make_routine, capsys):
    d = make_routine(slug="replay-json")
    _transcript(d, "20260101-000000", _pushing())
    assert cg.cmd_gate_replay(_args("replay-json", regex=["^util:git push"], json=True)) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["routine"] == "replay-json"
    assert doc["runs"][0]["run"] == "20260101-000000"
    assert doc["totals"]["reminders"][0]["holds"] == 1


def test_an_unknown_routine_exits_one_naming_where_it_looked(cli_server, capsys):
    assert cg.cmd_gate_replay(_args("nosuchroutine")) == 1
    assert "no routine `nosuchroutine`" in capsys.readouterr().err


def test_a_config_problem_goes_to_stderr_so_the_json_stays_parseable(cli_server, make_routine,
                                                                     monkeypatch, capsys):
    """Found by running the command against a real archived transcript rather than a fixture: a
    jailed shell cannot read the server config, the loader reports that as a problem, and with
    the line on stdout the document in front of it was no longer JSON (`json.load` raised on
    character 0). A report channel whose output cannot be piped answers nobody, so the
    diagnostic and the document go to different streams and this says so.
    """
    d = make_routine(slug="replay-noisy")
    _transcript(d, "20260101-000000", _pushing())
    server, _ = instance.load_server_config()
    monkeypatch.setattr(instance, "load_server_config",
                        lambda: (server, ["config.yaml: unreadable (Permission denied)"]))

    assert cg.cmd_gate_replay(_args("replay-noisy", regex=["^util:git push"], json=True)) == 0

    captured = capsys.readouterr()
    assert json.loads(captured.out)["routine"] == "replay-noisy"
    assert "unreadable" in captured.err


def test_without_a_candidate_the_routines_live_set_is_replayed(cli_server, make_routine,
                                                               capsys):
    """The default subject is what a run of that routine would actually hold — an empty store
    is a legitimate answer (no reminders, no fires), not an error.
    """
    d = make_routine(slug="replay-live")
    _transcript(d, "20260101-000000", _pushing())
    assert cg.cmd_gate_replay(_args("replay-live")) == 0
    out = capsys.readouterr().out
    assert "replay-live: 1 runs, 1 turns replayed" in out
    assert "would have held" not in out
