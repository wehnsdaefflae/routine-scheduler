"""A script call that FAILS is shown the `usage:` block the script declares, so its arguments are
told and not guessed. The header is read from the source, without running it."""

from __future__ import annotations

import pytest

from helpers import server_for
from rsched.engine.loop.runtime import run_routine
from rsched.engine.observations.render import format_observation
from rsched.execution import scripts
from rsched.runs.transcript import read_events
from scripted_endpoint import finish

TS = "20260708-070000"

SCRIPT = '''"""ledger — append and list ledger rows.

usage: ledger add <kind> <text> | ledger list [--since DATE]
net: none
"""
'''


def _run(make_routine, scripted, monkeypatch, code: int, *, header: str = SCRIPT):
    """One run whose script call exits `code`: the recorded observation."""
    d = make_routine(slug="scriptusage")
    (d / "scripts").mkdir()
    (d / "scripts" / "ledger.py").write_text(header, encoding="utf-8")
    monkeypatch.setattr("rsched.execution.scripts.run_script",
                        lambda *_a, **_k: (code, "", "ledger: error: arguments missing"))
    scripted([{"say": "adding the row", "kind": "script", "name": "ledger",
               "args": ["add", "note"]}, finish()])
    _status, run_dir = run_routine(d, server_for(d), run_ts=TS)
    events = read_events(run_dir / "transcript.jsonl")[0]
    return next(e["payload"] for e in events if e["type"] == "observation"
                and e["payload"].get("kind") == "script")


def test_a_failed_script_call_carries_its_declared_usage(make_routine, scripted, monkeypatch):
    obs = _run(make_routine, scripted, monkeypatch, 2)
    assert "ledger add <kind> <text> | ledger list [--since DATE]" in obs["usage"]
    assert "[usage] usage: ledger add <kind> <text>" in format_observation(obs)


@pytest.mark.parametrize(("code", "header"), [
    (0, SCRIPT), (2, '"""ledger — rows.\n\nnet: none\n"""\n')], ids=["it succeeded", "none declared"])
def test_a_call_with_nothing_to_correct_or_to_show_carries_no_usage(
        make_routine, scripted, monkeypatch, code, header):
    assert "usage" not in _run(make_routine, scripted, monkeypatch, code, header=header)


def test_usage_reads_the_header_without_running_the_script(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "boom.py").write_text(
        '"""boom — would raise.\n\nusage: boom <x>\n"""\nraise SystemExit(9)\n', encoding="utf-8")
    assert scripts.usage(tmp_path, "boom") == "usage: boom <x>"
    assert scripts.usage(tmp_path, "absent") == ""
