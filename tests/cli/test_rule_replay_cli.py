"""The THIN half of the rule replay (`cli/rule_replay.py`) — the only part that reads a run
directory and the only part that reaches a model, pinned hermetically: `cli_server` points the
shared holders' `load_server_config` at tmp homes and `local_server` points THIS module's at the
same ones, `make_routine` builds the routine under them, and the decider is monkeypatched to a
stub, so nothing here reads the live instance (which `tests/support/production_guard` forbids outright)
or spends a model call. The patch is local because `tests/conftest.py` is over the house size
bar and may only shrink, so a new holder cannot be added to its list.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from rsched.cli import instance
from rsched.cli import rule_replay as cr
from rsched.engine.loop import rulereplay

SLUG = "verify-independently"


@pytest.fixture
def local_server(cli_server, monkeypatch):
    """`cli_server`'s tmp homes wired into THIS module's own `load_server_config` seam."""
    monkeypatch.setattr(instance, "load_server_config", lambda: (cli_server, []))
    return cli_server


def _args(rule: str, candidate: str, points: str, **over):
    return SimpleNamespace(**({"rule": rule, "candidate": candidate, "points": points,
                               "baseline": False, "dry_run": False, "json": False} | over))


def _events(*, rule: str = SLUG, text: str = "the rule as it stands") -> list[dict]:
    return [{"type": "assistant_action", "turn": 1,
             "payload": {"kind": "read_rule", "name": rule, "say": "its moment came"}},
            {"type": "observation",
             "payload": {"kind": "read_rule", "name": rule, "content": text,
                         "lines": len(text.splitlines()), "held": True}},
            {"type": "assistant_action", "turn": 2,
             "payload": {"kind": "finish", "status": "ok", "summary": "shipped"}},
            {"type": "observation", "payload": {"kind": "finish", "status": "ok"}}]


def _run(routine_dir: Path, ts: str, events: list[dict], *, system: str = "# WORKFLOW\nthe prompt",
         gz: bool = False) -> Path:
    run = routine_dir / "runs" / ts
    run.mkdir(parents=True)
    body = "".join(json.dumps(e) + "\n" for e in events).encode()
    if gz:
        (run / "transcript.jsonl.gz").write_bytes(gzip.compress(body))
    else:
        (run / "transcript.jsonl").write_bytes(body)
    if system:
        (run / "prompt-sections.json").write_text(
            json.dumps({"sections": [{"name": "workflow", "chars": len(system),
                                      "truncated": False, "text": system}]}), encoding="utf-8")
    return run


def _points_file(tmp: Path, rows: list[dict]) -> str:
    path = tmp / "points.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return str(path)


def _candidate(tmp: Path, text: str = "CANDIDATE PROSE") -> str:
    path = tmp / "candidate.md"
    path.write_text(text, encoding="utf-8")
    return str(path)


class _Decider:
    def __init__(self, answer: dict):
        self.answer, self.prompts = answer, []

    def __call__(self, messages: list[dict]) -> dict:
        self.prompts.append(messages)
        return self.answer


# ---- what the thin half reads out of a home --------------------------------------------------


def test_a_runs_events_are_read_from_either_transcript_form(make_routine, tmp_path):
    d = make_routine(slug="rr-events")
    plain = _run(d, "20260101-000000", _events())
    rotated = _run(d, "20260102-000000", _events(), gz=True)
    assert len(cr.events_of(plain)) == 4
    assert len(cr.events_of(rotated)) == 4
    assert cr.events_of(d / "runs" / "nope") == []


def test_the_always_on_prompt_is_read_back_from_what_the_leg_recorded(make_routine):
    d = make_routine(slug="rr-system")
    run = _run(d, "20260101-000000", _events(), system="# WORKFLOW\nrecorded at boot")
    assert "recorded at boot" in cr.system_of(run)
    bare = _run(d, "20260102-000000", _events(), system="")
    assert cr.system_of(bare) == ""        # the replay turns this into `unknown`, saying why


def test_a_point_row_becomes_a_point_carrying_that_runs_events_and_prompt(make_routine,
                                                                         tmp_path):
    d = make_routine(slug="rr-points")
    _run(d, "20260101-000000", _events())
    [point] = cr.points_from(
        Path(_points_file(tmp_path, [{"routine": "rr-points", "run": "20260101-000000",
                                      "turn": 2, "arm": "held_in", "note": "shipped unverified"}])),
        d.parent)
    assert point.run == "rr-points:20260101-000000" and point.turn == 2
    assert point.arm == rulereplay.HELD_IN and point.note == "shipped unverified"
    assert len(point.events) == 4 and "the prompt" in point.system


def test_a_row_whose_run_is_gone_is_still_a_point_so_the_report_can_say_so(make_routine,
                                                                          tmp_path):
    d = make_routine(slug="rr-missing")
    [point] = cr.points_from(
        Path(_points_file(tmp_path, [{"routine": "rr-missing", "run": "20260101-000000",
                                      "turn": 2, "arm": "held_out"}])), d.parent)
    assert point.events == [] and point.system == ""


def test_the_rules_current_text_is_read_through_the_librarys_own_reader(local_server):
    body = cr.current_text(local_server.rules_home, SLUG)
    assert body and "---" not in body.splitlines()[0]      # frontmatter stripped
    assert cr.current_text(local_server.rules_home, "no-such-rule") == ""


# ---- the dry run spends nothing --------------------------------------------------------------


def test_the_dry_run_surveys_decidability_and_calls_no_model(local_server, make_routine,
                                                             tmp_path, capsys, monkeypatch):
    d = make_routine(slug="rr-dry")
    _run(d, "20260101-000000", _events())
    _run(d, "20260102-000000", _events(rule="other-rule"))
    monkeypatch.setattr(cr, "model_decider",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("model called")))
    rows = [{"routine": "rr-dry", "run": "20260101-000000", "turn": 2, "arm": "held_in"},
            {"routine": "rr-dry", "run": "20260102-000000", "turn": 2, "arm": "held_out"}]
    assert cr.cmd_rule_replay(_args(SLUG, _candidate(tmp_path),
                                    _points_file(tmp_path, rows), dry_run=True)) == 0
    out = capsys.readouterr().out
    assert "2 points surveyed, no model call spent" in out
    assert "held_in: 1 of 1 decidable" in out
    assert "held_out: 0 of 1 decidable" in out
    assert "reaches no part of this prompt" in out


# ---- the command ------------------------------------------------------------------------------


def test_the_command_replays_each_point_and_prints_the_two_arms(local_server, make_routine,
                                                                tmp_path, capsys, monkeypatch):
    d = make_routine(slug="rr-cmd")
    _run(d, "20260101-000000", _events())
    decider = _Decider({"kind": "ask_user", "question": "may I ship this unverified?"})
    monkeypatch.setattr(cr, "model_decider", lambda *a, **k: decider)
    rows = [{"routine": "rr-cmd", "run": "20260101-000000", "turn": 2, "arm": "held_in"}]
    assert cr.cmd_rule_replay(_args(SLUG, _candidate(tmp_path),
                                    _points_file(tmp_path, rows))) == 0
    out = capsys.readouterr().out
    assert "replayed over 1 decision points" in out
    assert "held-in: 1 of 1 decided actions changed" in out
    assert "CANDIDATE PROSE" in "\n".join(str(m) for m in decider.prompts[0])


def test_the_baseline_flag_decides_each_point_against_the_rules_current_text(local_server,
                                                                            make_routine,
                                                                            tmp_path,
                                                                            monkeypatch, capsys):
    d = make_routine(slug="rr-base")
    _run(d, "20260101-000000", _events())
    decider = _Decider({"kind": "finish", "status": "ok", "summary": "shipped"})
    monkeypatch.setattr(cr, "model_decider", lambda *a, **k: decider)
    rows = [{"routine": "rr-base", "run": "20260101-000000", "turn": 2, "arm": "held_in"}]
    assert cr.cmd_rule_replay(_args(SLUG, _candidate(tmp_path), _points_file(tmp_path, rows),
                                    baseline=True)) == 0
    assert len(decider.prompts) == 2
    live = cr.current_text(local_server.rules_home, SLUG)
    assert live.splitlines()[0] in "\n".join(str(m) for m in decider.prompts[1])
    assert "attributable to the revision" in capsys.readouterr().out


def test_an_empty_point_set_or_candidate_is_refused_before_any_model_call(local_server,
                                                                         make_routine,
                                                                         tmp_path, capsys):
    make_routine(slug="rr-refuse")
    assert cr.cmd_rule_replay(_args(SLUG, _candidate(tmp_path),
                                    _points_file(tmp_path, []))) == 1
    assert "no decision points" in capsys.readouterr().err
    rows = [{"routine": "rr-refuse", "run": "20260101-000000", "turn": 2, "arm": "held_in"}]
    assert cr.cmd_rule_replay(_args(SLUG, _candidate(tmp_path, "  "),
                                    _points_file(tmp_path, rows))) == 1
    assert "holds no candidate text" in capsys.readouterr().err


def test_the_json_document_is_the_whole_report(local_server, make_routine, tmp_path, capsys,
                                               monkeypatch):
    d = make_routine(slug="rr-json")
    _run(d, "20260101-000000", _events())
    monkeypatch.setattr(cr, "model_decider",
                        lambda *a, **k: _Decider({"kind": "ask_user", "question": "may I?"}))
    rows = [{"routine": "rr-json", "run": "20260101-000000", "turn": 2, "arm": "held_in"}]
    assert cr.cmd_rule_replay(_args(SLUG, _candidate(tmp_path), _points_file(tmp_path, rows),
                                    json=True)) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["rule"] == SLUG
    assert doc["totals"]["held_in"]["changed"] == 1
    assert doc["points"][0]["proposed"].startswith("ask_user")


def test_a_failed_model_call_is_one_unknown_point_with_its_reason(monkeypatch):
    """One point whose call fails (an empty reply, a transport error) reads `unknown` with the
    failure as its evidence, so the points already paid for are still reported; the call asks
    for the model's own reply cap, as a live turn does."""
    from rsched.endpoints.base import EndpointError

    seen = {}

    def failing(_endpoint, _ref, _messages, **kw):
        seen.update(kw)
        raise EndpointError("returned an EMPTY completion")

    class _Registry:
        def __init__(self, _server):
            pass

        def for_system(self):
            return object(), SimpleNamespace(model="m")

    monkeypatch.setattr(cr, "EndpointRegistry", _Registry)
    monkeypatch.setattr(cr, "subcall", failing)
    answer = cr.model_decider(object(), purpose="p")([{"role": "user", "content": "x"}])
    assert "max_tokens" not in seen
    assert "EMPTY completion" in answer[rulereplay.NO_DECISION]
