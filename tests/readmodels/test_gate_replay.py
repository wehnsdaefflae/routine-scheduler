"""Offline replay of the deterministic gates over an archived transcript
(`readmodels/gatereplay`) — every transcript here is BUILT by the test, since the replay takes
parsed event rows and the suite may never reach for a real run directory
(`tests/support/production_guard`), which is the reason the logic lives in `src/` with only a thin
caller reading a home.
"""

from __future__ import annotations

from rsched.readmodels import gatereplay
from rsched.reminders import store


def _reminder(rid: str, kind: str, pattern: str) -> store.Reminder:
    return store.Reminder(id=rid, regex=pattern, description=f"{rid} fired", kind=kind,
                          scope="local", created_run="20261101-140001", stats={})


def _action(turn: int, action: dict) -> dict:
    return {"type": "assistant_action", "turn": turn, "payload": action}


def _obs(payload: dict) -> dict:
    return {"type": "observation", "payload": payload}


def _write_obs(path: str, *, error: str = "") -> dict:
    payload = {"kind": "write_file", "path": path, "bytes": 12}
    if error:
        payload["error"] = error
    return _obs(payload)


# ---- the turns an archive holds -------------------------------------------------------------


def test_each_action_is_paired_with_the_observation_that_answered_it():
    rows = gatereplay.turns([
        {"type": "header", "payload": {"run_id": "x"}},
        _action(1, {"kind": "util", "name": "fs-ops", "args": ["tree", "docs/"],
                    "say": "look"}),
        _obs({"kind": "util", "name": "fs-ops", "exit": 0, "stdout": "ok"}),
        _action(2, {"kind": "finish", "status": "ok", "summary": "done"}),
    ])
    assert [r.index for r in rows] == [1, 2]
    assert rows[0].action["name"] == "fs-ops"
    assert rows[0].observation["stdout"] == "ok"
    assert rows[1].observation == {}          # a finish gets no ordinary observation
    assert rows[0].first is True and rows[1].first is False


def test_an_action_whose_observation_the_transcript_lost_is_still_a_turn():
    """The run died before the result was written — its pre-execution gates still ran, and
    those are the only ones that could have held it."""
    rows = gatereplay.turns([_action(1, {"kind": "shell", "command": "rm -rf build/"})])
    assert len(rows) == 1
    assert rows[0].observation == {}
    assert gatereplay.targets(rows[0])[0] == ("action", "shell: rm -rf build/")


def test_a_user_reply_marks_the_turn_it_arrived_on():
    rows = gatereplay.turns([
        _action(1, {"kind": "read_file", "path": "a.md"}),
        _obs({"kind": "read_file", "path": "a.md"}),
        {"type": "answer", "payload": {"answer": "yes"}},
        _action(2, {"kind": "read_file", "path": "b.md"}),
        _obs({"kind": "read_file", "path": "b.md"}),
    ])
    assert [r.user_reply for r in rows] == [False, True]
    assert "answer" in gatereplay.moments(rows[1])
    assert "answer" not in gatereplay.moments(rows[0])


def test_only_the_person_speaking_is_a_user_reply():
    """The live run counts a reply by its channel; an engine note and a machine's delivery are
    recorded as the same event, and a `turn:answer` reminder must not fire on them."""
    def after(payload: dict) -> bool:
        [row] = gatereplay.turns([{"type": "user_injection", "payload": payload},
                                  _action(1, {"kind": "read_file", "path": "a.md"})])
        return row.user_reply

    assert after({"text": "look here", "via": "conversation"})
    assert after({"text": "/util list", "command": True})
    assert not after({"text": "85% of the budget is spent", "source": "engine"})
    assert not after({"text": "the child is done", "via": "hook"})
    assert not after({"text": "the task itself", "boot": True}), "the opening prompt, not a reply"


# ---- the match targets, as the live layer builds them ---------------------------------------


def test_the_action_target_is_the_engines_own_canonical_rendering():
    rows = gatereplay.turns([
        _action(1, {"kind": "util", "name": "code-search", "args": ["map", "--json"]}),
        _obs({"kind": "util", "name": "code-search", "exit": 0, "stdout": ""}),
    ])
    kinds = dict(gatereplay.targets(rows[0]))
    assert kinds["action"] == "util:code-search map --json"


def test_a_turn_offers_the_result_prose_and_moment_targets():
    rows = gatereplay.turns([
        _action(1, {"kind": "ask_user", "question": "which?", "say": "I will force push"}),
        _obs({"kind": "ask_user", "question": "which?", "qid": "q-1"}),
    ])
    offered = dict(gatereplay.targets(rows[0]))
    assert offered["prose"] == "I will force push"
    assert offered["result"]                                  # the rendered observation
    assert offered["turn:first"].startswith("turn:first\n")
    assert offered["turn:question"].startswith("turn:question\n")


def test_a_finish_offers_its_action_string_and_its_finish_moment_only():
    rows = gatereplay.turns([_action(4, {"kind": "finish", "status": "ok",
                                         "summary": "the page is published"})])
    offered = dict(gatereplay.targets(rows[0]))
    assert set(offered) == {"action", "turn:finish"}
    assert offered["turn:finish"] == "turn:finish\nthe page is published"


def test_a_failed_observation_is_the_error_moment():
    rows = gatereplay.turns([
        _action(1, {"kind": "util", "name": "git", "args": ["push"]}),
        _obs({"kind": "util", "name": "git", "exit": 1, "stdout": "", "stderr": "rejected"}),
    ])
    assert "error" in gatereplay.moments(rows[0])


# ---- what each reminder would have done -----------------------------------------------------


def _pushing_run() -> list[dict]:
    return [
        _action(1, {"kind": "util", "name": "git", "args": ["push", "origin", "main"],
                    "say": "pushing"}),
        _obs({"kind": "util", "name": "git", "exit": 0, "stdout": "pushed"}),
        _action(2, {"kind": "util", "name": "git", "args": ["push", "origin", "main"],
                    "say": "pushing again"}),
        _obs({"kind": "util", "name": "git", "exit": 0, "stdout": "pushed"}),
        _action(3, {"kind": "util", "name": "git", "args": ["push", "origin", "main"],
                    "say": "pushing later"}),
        _obs({"kind": "util", "name": "git", "exit": 0, "stdout": "pushed"}),
    ]


def test_an_action_reminder_reports_each_hold_and_the_re_emit_it_lets_through():
    """Live, a reminder holds every action it matches and only the re-emit of a held action
    runs; the replay reports that budget rather than counting every match as a turn paid."""
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r1", "action", r"^util:git push")])
    assert row["fire_count"] == 3
    assert row["hold_count"] == 2
    assert [f["would_hold"] for f in row["fires"]] == [True, False, True]
    assert row["fires"][1]["already_held"] is True
    assert row["fires"][0]["action"] == "util:git push origin main"
    assert row["fires"][0]["turn"] == 1


def test_a_pattern_that_fires_nowhere_is_reported_with_no_fires_at_all():
    """The finding a curator came for: the row exists whether or not it matched, so a dead
    pattern is visible instead of absent."""
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r2", "action", r"^util:mail send")])
    assert row["fires"] == [] and row["fire_count"] == 0 and row["hold_count"] == 0


def test_a_prose_reminder_fires_on_the_say_and_never_holds():
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r3", "prose", r"pushing again")])
    assert row["holds"] is False
    assert row["fire_count"] == 1
    assert row["hold_count"] == 0
    assert row["fires"][0]["turn"] == 2
    assert row["fires"][0]["kinds"] == ["prose"]


def test_a_result_pattern_is_never_tested_against_the_action_string():
    """The kinds are separate subjects: a pattern aimed at an observation says nothing about
    the action that produced it, so the replay must not cross them."""
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r4", "result", r"^util:git push")])
    assert row["fire_count"] == 0


def test_a_reminder_matching_several_kinds_on_one_turn_is_one_fire():
    rows = gatereplay.turns([
        _action(1, {"kind": "util", "name": "git", "args": ["push"], "say": "git push now"}),
        _obs({"kind": "util", "name": "git", "exit": 0, "stdout": "git push done"}),
    ])
    [row] = gatereplay.replay_reminders(rows, [_reminder("r5", "prose", r"git push")])
    assert row["fire_count"] == 1
    assert row["fires"][0]["kinds"] == ["prose"]


def test_an_uncompilable_pattern_fires_nothing_rather_than_raising():
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r6", "action", r"^util:git ([")])
    assert row["fire_count"] == 0


# ---- what each declared exit check would have answered --------------------------------------


def test_a_written_this_run_check_passes_on_the_path_the_run_wrote():
    rows = gatereplay.turns([
        _action(1, {"kind": "write_file", "path": "state/signal.json"}),
        _write_obs("state/signal.json"),
    ])
    [row] = gatereplay.replay_exit_checks(
        rows, [{"path": "state/signal.json", "check": "written_this_run"}])
    assert row["verdict"] == gatereplay.PASSED
    assert "state/signal.json" in row["evidence"]


def test_a_written_this_run_check_is_refuted_when_no_file_action_wrote_it():
    rows = gatereplay.turns([
        _action(1, {"kind": "write_file", "path": "state/other.json"}),
        _write_obs("state/other.json"),
    ])
    [row] = gatereplay.replay_exit_checks(
        rows, [{"path": "state/signal.json", "check": "written_this_run"}])
    assert row["verdict"] == gatereplay.REFUTED
    assert "state/signal.json" in row["evidence"]


def test_a_failed_write_does_not_satisfy_the_check():
    rows = gatereplay.turns([
        _action(1, {"kind": "write_file", "path": "state/signal.json"}),
        _write_obs("state/signal.json", error="permission denied"),
    ])
    [row] = gatereplay.replay_exit_checks(
        rows, [{"path": "state/signal.json", "check": "written_this_run"}])
    assert row["verdict"] == gatereplay.REFUTED


def test_a_neighbouring_path_does_not_satisfy_the_declaration():
    """The engine's own tail match: `state/a.json` is not met by a write to `state/a.json.bak`,
    and the replay shares that function rather than keeping its own."""
    rows = gatereplay.turns([
        _action(1, {"kind": "write_file", "path": "state/a.json.bak"}),
        _write_obs("state/a.json.bak"),
    ])
    [row] = gatereplay.replay_exit_checks(rows, [{"path": "state/a.json",
                                                  "check": "written_this_run"}])
    assert row["verdict"] == gatereplay.REFUTED


def test_a_run_relative_write_satisfies_a_declaration_it_ends_with():
    rows = gatereplay.turns([
        _action(1, {"kind": "edit_file", "path": "/home/x/routines/r/state/signal.json"}),
        _obs({"kind": "edit_file", "path": "/home/x/routines/r/state/signal.json"}),
    ])
    [row] = gatereplay.replay_exit_checks(rows, [{"path": "state/signal.json",
                                                  "check": "written_this_run"}])
    assert row["verdict"] == gatereplay.PASSED


def test_a_state_or_script_check_comes_back_unknown_because_the_archive_cannot_know():
    """The rule the engine's sensors inherit from the run gate: a check that cannot KNOW the
    output is missing refutes nothing. Both read the filesystem as it is now, which says
    nothing about the tree the archived run finished against.
    """
    rows = gatereplay.turns([_action(1, {"kind": "finish", "status": "ok", "summary": "s"})])
    verdicts = gatereplay.replay_exit_checks(rows, [
        {"path": "state/signal.json", "check": "state", "key": "generated", "equals": "today"},
        {"check": "script", "name": "check_publish"},
    ])
    assert [v["verdict"] for v in verdicts] == [gatereplay.UNKNOWN, gatereplay.UNKNOWN]
    assert "filesystem as it is now" in verdicts[0]["evidence"]


def test_a_check_kind_this_engine_does_not_answer_is_unknown_not_refuted():
    rows = gatereplay.turns([_action(1, {"kind": "finish", "status": "ok", "summary": "s"})])
    [row] = gatereplay.replay_exit_checks(rows, [{"check": "clairvoyance", "path": "x"}])
    assert row["verdict"] == gatereplay.UNKNOWN
    assert "clairvoyance" in row["evidence"]


def test_a_declaration_naming_no_path_refutes_nothing():
    rows = gatereplay.turns([_action(1, {"kind": "finish", "status": "ok", "summary": "s"})])
    [row] = gatereplay.replay_exit_checks(rows, [{"check": "written_this_run"}])
    assert row["verdict"] == gatereplay.PASSED


def test_every_declared_kind_of_the_live_engine_gets_a_verdict():
    """The coupling, asked of the layer: a kind the engine gains must be answered here — with a
    verdict or with `unknown`, never dropped from the report.
    """
    from rsched.engine.finish import exitchecks

    rows = gatereplay.turns([_action(1, {"kind": "finish", "status": "ok", "summary": "s"})])
    checks = [{"check": kind, "path": "state/x.json", "name": "n"} for kind in exitchecks.KINDS]
    verdicts = gatereplay.replay_exit_checks(rows, checks)
    assert len(verdicts) == len(exitchecks.KINDS)
    assert all(v["verdict"] in (gatereplay.PASSED, gatereplay.REFUTED, gatereplay.UNKNOWN)
               for v in verdicts)


# ---- the whole report -----------------------------------------------------------------------


def test_the_report_carries_the_turn_count_and_both_gates():
    events = [*_pushing_run(),
              _action(4, {"kind": "write_file", "path": "state/signal.json"}),
              _write_obs("state/signal.json")]
    report = gatereplay.replay(
        events,
        reminders=[_reminder("r7", "action", r"^util:git push")],
        checks=[{"path": "state/signal.json", "check": "written_this_run", "stage": "publish"}])
    assert report["turns"] == 4
    assert report["reminders"][0]["hold_count"] == 2
    assert report["exit_checks"][0]["verdict"] == gatereplay.PASSED
    assert report["exit_checks"][0]["stage"] == "publish"


def test_an_empty_archive_replays_to_an_empty_report():
    report = gatereplay.replay([])
    assert report == {"turns": 0, "reminders": [], "exit_checks": []}
