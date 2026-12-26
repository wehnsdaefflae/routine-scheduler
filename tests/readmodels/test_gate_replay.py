"""What a run's deterministic gates would have done over an archived transcript: each reminder's
fires and holds, each declared exit check's verdict, each rule assist. A gate the archive cannot
answer says so and is never counted as passed or refuted."""

from __future__ import annotations

from rsched.engine.assists.predicates import PREDICATES
from rsched.engine.finish import exitchecks
from rsched.library.assists import Assist
from rsched.readmodels import gatereplay, gatereplay_assists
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


def test_each_action_is_paired_with_the_observation_that_answered_it():
    """The finish is a turn too and has no observation."""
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
    """The run died before the result was written, and the gates before the action still ran."""
    rows = gatereplay.turns([_action(1, {"kind": "shell", "command": "rm -rf build/"})])
    assert len(rows) == 1
    assert rows[0].observation == {}
    assert gatereplay.targets(rows[0])[0] == ("action", "shell: rm -rf build/")


def test_a_user_reply_marks_the_turn_it_arrived_on():
    """An answer belongs to the turn after it, where the live layer sees it."""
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
    """An engine's note and a machine's delivery are recorded as the same event, and a reminder on
    the person's answer must not fire on them."""
    def after(payload: dict) -> bool:
        [row] = gatereplay.turns([{"type": "user_injection", "payload": payload},
                                  _action(1, {"kind": "read_file", "path": "a.md"})])
        return row.user_reply

    assert after({"text": "look here", "via": "conversation"})
    assert after({"text": "/util list", "command": True})
    assert not after({"text": "85% of the budget is spent", "source": "engine"})
    assert not after({"text": "the child is done", "via": "hook"})
    assert not after({"text": "the task itself", "boot": True}), "the opening prompt, not a reply"


def test_the_action_target_is_the_engines_own_canonical_rendering():
    """A pattern is matched against the string the live gate matches, or the replay tests another
    pattern."""
    rows = gatereplay.turns([
        _action(1, {"kind": "util", "name": "code-search", "args": ["map", "--json"]}),
        _obs({"kind": "util", "name": "code-search", "exit": 0, "stdout": ""}),
    ])
    kinds = dict(gatereplay.targets(rows[0]))
    assert kinds["action"] == "util:code-search map --json"


def test_a_turn_offers_the_result_prose_and_moment_targets():
    """What the run said, what came back, and the named moments of the turn."""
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
    """No observation follows it, so there is no result to match."""
    rows = gatereplay.turns([_action(4, {"kind": "finish", "status": "ok",
                                         "summary": "the page is published"})])
    offered = dict(gatereplay.targets(rows[0]))
    assert set(offered) == {"action", "turn:finish"}
    assert offered["turn:finish"] == "turn:finish\nthe page is published"


def test_a_failed_observation_is_the_error_moment():
    """A non-zero exit is what a reminder on errors waits for."""
    rows = gatereplay.turns([
        _action(1, {"kind": "util", "name": "git", "args": ["push"]}),
        _obs({"kind": "util", "name": "git", "exit": 1, "stdout": "", "stderr": "rejected"}),
    ])
    assert "error" in gatereplay.moments(rows[0])


def _pushing_run() -> list[dict]:
    """The same push three times, each with something else said."""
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
    """Live, a reminder holds every action it matches and only the re-emit of a held one runs, so
    three matches are two holds."""
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r1", "action", r"^util:git push")])
    assert row["fire_count"] == 3
    assert row["hold_count"] == 2
    assert [f["would_hold"] for f in row["fires"]] == [True, False, True]
    assert row["fires"][1]["already_held"] is True
    assert row["fires"][0]["action"] == "util:git push origin main"
    assert row["fires"][0]["turn"] == 1


def test_a_pattern_that_fires_nowhere_is_reported_with_no_fires_at_all():
    """A dead pattern is a row with zero fires, not an absent one: that is what a curator looks for.
    """
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r2", "action", r"^util:mail send")])
    assert row["fires"] == [] and row["fire_count"] == 0 and row["hold_count"] == 0


def test_a_prose_reminder_fires_on_the_say_and_never_holds():
    """It advises on what was said and stops nothing."""
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r3", "prose", r"pushing again")])
    assert row["holds"] is False
    assert row["fire_count"] == 1
    assert row["hold_count"] == 0
    assert row["fires"][0]["turn"] == 2
    assert row["fires"][0]["kinds"] == ["prose"]


def test_a_result_pattern_is_never_tested_against_the_action_string():
    """The kinds are separate subjects: a pattern for observations says nothing about the action."""
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r4", "result", r"^util:git push")])
    assert row["fire_count"] == 0


def test_a_reminder_matching_several_kinds_on_one_turn_is_one_fire():
    """One turn, one fire, whatever else on that turn carries the words."""
    rows = gatereplay.turns([
        _action(1, {"kind": "util", "name": "git", "args": ["push"], "say": "git push now"}),
        _obs({"kind": "util", "name": "git", "exit": 0, "stdout": "git push done"}),
    ])
    [row] = gatereplay.replay_reminders(rows, [_reminder("r5", "prose", r"git push")])
    assert row["fire_count"] == 1
    assert row["fires"][0]["kinds"] == ["prose"]


def test_an_uncompilable_pattern_fires_nothing_rather_than_raising():
    """One bad row does not cost the report on the others."""
    rows = gatereplay.turns(_pushing_run())
    [row] = gatereplay.replay_reminders(rows, [_reminder("r6", "action", r"^util:git ([")])
    assert row["fire_count"] == 0


def _written(declared: str, *events: dict) -> dict:
    """The verdict of one written-this-run check over the events given."""
    [row] = gatereplay.replay_exit_checks(gatereplay.turns(list(events)),
                                          [{"path": declared, "check": "written_this_run"}])
    return row


def test_a_written_this_run_check_passes_on_a_file_action_that_wrote_the_path():
    """By the engine's own tail match, so a path written in full meets its relative declaration."""
    for path in ("state/signal.json", "/home/x/routines/r/state/signal.json"):
        row = _written("state/signal.json", _action(1, {"kind": "write_file", "path": path}),
                       _write_obs(path))
        assert row["verdict"] == gatereplay.PASSED
        assert "state/signal.json" in row["evidence"]


def test_a_written_this_run_check_is_refuted_by_another_path_or_a_failed_write():
    """A neighbour that only starts the same is another path, and a refused write wrote nothing."""
    for path, error in (("state/other.json", ""), ("state/signal.json.bak", ""),
                        ("state/signal.json", "permission denied")):
        row = _written("state/signal.json", _action(1, {"kind": "write_file", "path": path}),
                       _write_obs(path, error=error))
        assert row["verdict"] == gatereplay.REFUTED, path
        assert "state/signal.json" in row["evidence"]


def test_a_state_or_script_check_comes_back_unknown_because_the_archive_cannot_know():
    """Both read the filesystem as it is now, which says nothing about the tree the archived run
    finished against."""
    rows = gatereplay.turns([_action(1, {"kind": "finish", "status": "ok", "summary": "s"})])
    verdicts = gatereplay.replay_exit_checks(rows, [
        {"path": "state/signal.json", "check": "state", "key": "generated", "equals": "today"},
        {"check": "script", "name": "check_publish"},
    ])
    assert [v["verdict"] for v in verdicts] == [gatereplay.UNKNOWN, gatereplay.UNKNOWN]
    assert "filesystem as it is now" in verdicts[0]["evidence"]


def test_a_check_kind_this_engine_does_not_answer_is_unknown_not_refuted():
    """An unknown check refutes nothing."""
    rows = gatereplay.turns([_action(1, {"kind": "finish", "status": "ok", "summary": "s"})])
    [row] = gatereplay.replay_exit_checks(rows, [{"check": "clairvoyance", "path": "x"}])
    assert row["verdict"] == gatereplay.UNKNOWN
    assert "clairvoyance" in row["evidence"]


def test_a_declaration_naming_no_path_refutes_nothing():
    """There is nothing it could be missing."""
    rows = gatereplay.turns([_action(1, {"kind": "finish", "status": "ok", "summary": "s"})])
    [row] = gatereplay.replay_exit_checks(rows, [{"check": "written_this_run"}])
    assert row["verdict"] == gatereplay.PASSED


def test_every_declared_kind_of_the_live_engine_gets_a_verdict():
    """A kind the engine gains is answered here, with a verdict or with unknown, and never dropped
    from the report."""
    rows = gatereplay.turns([_action(1, {"kind": "finish", "status": "ok", "summary": "s"})])
    checks = [{"check": kind, "path": "state/x.json", "name": "n"} for kind in exitchecks.KINDS]
    verdicts = gatereplay.replay_exit_checks(rows, checks)
    assert len(verdicts) == len(exitchecks.KINDS)
    assert all(v["verdict"] in (gatereplay.PASSED, gatereplay.REFUTED, gatereplay.UNKNOWN)
               for v in verdicts)


def test_the_report_carries_the_turn_count_and_both_gates():
    """One report per run, each check under the stage that declared it."""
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
    """No events is no turns, not an error."""
    report = gatereplay.replay([])
    assert report == {"turns": 0, "reminders": [], "exit_checks": []}


def _assist(predicate: str, moment: str) -> Assist:
    return Assist(rule="r", id=predicate, moment=moment, predicate=predicate, payload="line",
                  line="do the thing")


FAIL = {"kind": "util", "name": "fetch", "exit": 1, "stdout": "", "stderr": "boom"}


def _say(turn: int, **payload) -> dict:
    return _action(turn, payload)


def test_every_assist_predicate_is_replayed_or_says_why_not():
    """A predicate the engine gains must be sorted into one of the two."""
    assert gatereplay_assists.REPLAYED | set(gatereplay_assists.NOT_REPLAYED) == set(PREDICATES)
    assert not gatereplay_assists.REPLAYED & set(gatereplay_assists.NOT_REPLAYED)
    assert set(gatereplay_assists.PARTIAL) <= gatereplay_assists.REPLAYED


def test_an_assist_on_a_second_failure_fires_once_and_the_record_says_whether_it_did():
    """The tally reaches two on the second failing observation and a third does not fire again;
    whether it fired live is read from the record."""
    a = _assist("repeated-failure", "observation")
    events = [_say(1, kind="util", name="fetch"), _obs(FAIL),
              _say(2, kind="util", name="fetch"), _obs({**FAIL, "assists": [a.key]}),
              _say(3, kind="util", name="fetch"), _obs(FAIL)]
    [row] = gatereplay_assists.replay(events, [a])
    assert (row["would"], row["did"], row["replayed"]) == (2, True, True)


def test_an_assist_on_a_correction_fires_at_the_next_boundary_and_not_on_an_engines_note():
    """What a person said, and neither an engine's note nor the arrival of a resumed leg."""
    a = _assist("user-corrected", "boundary")
    note = {"type": "user_injection", "payload": {"text": "n", "source": "engine"}}
    said = {"type": "user_injection", "payload": {"text": "no, the other one", "via": "web"}}
    leg = {"type": "user_injection", "payload": {"text": "resumed", "source": "engine",
                                                 "replay": False}}
    quiet = [_say(1, kind="note"), note, _say(2, kind="note"), leg, said, _say(3, kind="note")]
    assert gatereplay_assists.replay(quiet, [a])[0]["would"] is None
    [row] = gatereplay_assists.replay([_say(1, kind="note"), said, _say(2, kind="note")], [a])
    assert row["would"] == 2


def test_an_assist_the_archive_cannot_answer_says_why_and_the_totals_count_the_rest():
    """The totals set what would fire against what did."""
    gone, fell = _assist("uncheckpointed-repo-write", "pre-action"), \
        _assist("child-fell-short", "child-exit")
    events = [_say(1, kind="child"), {"type": "child_end", "payload": {"status": "failed"}}]
    rows = gatereplay_assists.replay(events, [gone, fell])
    assert rows[0]["replayed"] is False and "working tree" in rows[0]["why"]
    assert rows[1]["would"] == 1
    [_, t] = gatereplay_assists.totals([rows])
    assert (t["would"], t["did"], t["gained"], t["lost"]) == (1, 0, 1, 0)
