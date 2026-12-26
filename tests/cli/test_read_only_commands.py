"""The commands that only look: `census`, `gate-replay` and `rule-replay --dry-run` write nothing
under the instance, call no model, and keep a config problem off stdout, which holds their document.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rsched.cli import instance, main, rule_replay

TS = "20260101-000000"


@pytest.fixture
def words(cli_server, make_routine, tmp_path_factory) -> dict[str, list[str]]:
    """An instance with one archived run, and the command line of each command over it. The point
    file and the candidate are the caller's own, so they lie outside the instance."""
    routine = make_routine(slug="alpha")
    run = routine / "runs" / TS
    run.mkdir(parents=True)
    (run / "transcript.jsonl").write_text("".join(json.dumps(event) + "\n" for event in [
        {"type": "assistant_action", "turn": 1,
         "payload": {"kind": "util", "name": "git", "args": ["push"], "say": "pushing"}},
        {"type": "observation", "payload": {"kind": "util", "name": "git", "exit": 0}}]),
        encoding="utf-8")
    asked = tmp_path_factory.mktemp("asked")
    (points := asked / "points.json").write_text(json.dumps(
        [{"routine": "alpha", "run": TS, "turn": 1, "arm": "held_in"}]), encoding="utf-8")
    (candidate := asked / "candidate.md").write_text("CANDIDATE", encoding="utf-8")
    return {"census": ["census"],
            "gate-replay": ["gate-replay", "alpha", "--regex", "^util:git push"],
            "rule-replay": ["rule-replay", "verify-independently", str(candidate),
                            "--points", str(points), "--dry-run"]}


def _tree(root: Path) -> dict[str, tuple[int, bytes]]:
    return {str(p.relative_to(root)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
            for p in sorted(root.rglob("*"))}


@pytest.mark.parametrize("command", ["census", "gate-replay", "rule-replay"])
def test_it_answers_without_a_model_call_and_without_a_write(words, cli_server, monkeypatch,
                                                             capsys, command):
    """Compared as a tree with its mtimes, so a rewrite with the same content counts too."""
    monkeypatch.setattr(rule_replay, "model_decider",
                        lambda *a, **k: pytest.fail("a model was called"))
    instance_dir = cli_server.routines_home.parent
    before = _tree(instance_dir)
    assert main(words[command]) == 0
    assert capsys.readouterr().out.strip()
    assert _tree(instance_dir) == before


@pytest.mark.parametrize("command", ["census", "gate-replay", "rule-replay"])
def test_a_config_problem_goes_to_stderr_and_the_json_stays_parseable(words, cli_server, command,
                                                                      monkeypatch, capsys):
    """A jailed caller cannot read the config; the line saying so must not sit in front of the
    document it asked for."""
    monkeypatch.setattr(instance, "load_server_config",
                        lambda: (cli_server, ["config.yaml: unreadable (Permission denied)"]))
    assert main([*words[command], "--json"]) == 0
    captured = capsys.readouterr()
    assert isinstance(json.loads(captured.out), dict)
    assert "unreadable (Permission denied)" in captured.err


def test_the_human_form_says_a_config_problem_beside_its_answer(words, cli_server, monkeypatch,
                                                                capsys):
    """A person at the terminal gets both: the problem on stderr and the whole table on stdout."""
    monkeypatch.setattr(instance, "load_server_config",
                        lambda: (cli_server, ["config.yaml: unreadable (Permission denied)"]))
    assert main(words["census"]) == 0
    captured = capsys.readouterr()
    assert "unreadable (Permission denied)" in captured.err
    assert "action_kinds:" in captured.out and "Permission denied" not in captured.out
