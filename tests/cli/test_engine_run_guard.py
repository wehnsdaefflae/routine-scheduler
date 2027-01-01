"""`engine-run` puts a routine's run under the run guard and marks what it starts; a conversation
gets neither, because it keeps a session from one reply to the next.
"""

from __future__ import annotations

import os

import pytest
import yaml

from rsched.cli import main
from rsched.config import load_server_config
from rsched.core import leftovers, runguard
from rsched.daemon.engine_process import engine_cmd

TS = "20260827-190000"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    """Run `engine-run` in-process for a directory, as the daemon would start it, up to the
    point where the run itself begins. Returns (exit code, the mark the run would have seen).
    """
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"routines_home": str(tmp_path / "routines"),
                                    "conversations_home": str(tmp_path / "conversations"),
                                    "background_home": str(tmp_path / "background")}),
                    encoding="utf-8")
    server, _ = load_server_config(path)
    seen: dict[str, str | None] = {}

    def run_routine(routine_dir, srv, **kw):
        seen["mark"] = os.environ.get(leftovers.RUN_MARK)
        return "ok", None

    monkeypatch.setattr("rsched.engine.loop.runtime.run_routine", run_routine)
    monkeypatch.setattr("rsched.cli.run.signal.signal", lambda *a: None)
    monkeypatch.setattr("rsched.cli.run.set_sink", lambda sink: None)

    def start(home: str, slug: str) -> tuple[int, str | None]:
        target = tmp_path / home / slug
        target.mkdir(parents=True)
        (target / "routine.yaml").write_text("{}\n", encoding="utf-8")
        argv = engine_cmd(server, str(target), TS)
        return main(argv[argv.index("engine-run"):]), seen.get("mark", "never ran")

    return start


def test_a_routines_commands_carry_the_mark_the_daemon_searches_by(engine, tmp_path):
    """The engine reads the mark off its own command line, so it is spelled as the daemon spells
    it from the same two values.
    """
    code, mark = engine("routines", "marked")
    assert code == 0
    assert mark == leftovers.run_mark(str(tmp_path / "routines" / "marked"), TS)


def test_the_process_that_stood_guard_runs_nothing_and_returns_the_engines_code(engine,
                                                                               monkeypatch):
    """After the split one process is the engine and the other only waits for it."""
    monkeypatch.setattr(runguard, "stand_guard", lambda: 7)
    assert engine("routines", "guarded") == (7, "never ran")


def test_a_conversation_runs_unguarded_and_unmarked(engine, monkeypatch):
    """Its replies are separate engine processes, and a session opened in one is used in the
    next.
    """
    def refused() -> int:
        raise AssertionError("a conversation's engine asked for a guard")

    monkeypatch.setattr(runguard, "stand_guard", refused)
    assert engine("conversations", "chat") == (0, None)
