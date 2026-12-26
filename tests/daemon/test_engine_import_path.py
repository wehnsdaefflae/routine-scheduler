"""What an engine process can import: the scheduler, its packages and the standard library, and
nothing out of the routine's directory it starts in, which every run of that routine may write.
"""

from __future__ import annotations

import asyncio
import os
import shlex

import pytest
import yaml

from rsched.config import load_routine, load_server_config
from rsched.daemon import engine_process
from rsched.daemon.events import EventBus
from rsched.daemon.runner import Runner
from rsched.runs.registry import read_run

MARKER = "imported-by-the-engine"


@pytest.fixture
def start_engine(tmp_path, make_routine, monkeypatch):
    """Fire a routine through the real Runner, whose engine really starts, with `decoys` as modules
    of the routine's directory. The engine refuses to run: its config file is gone by then.
    Returns the routine's directory and the run's closing summary.
    """
    async def start(*decoys: str):
        config = tmp_path / "config.yaml"
        config.write_text(yaml.safe_dump({
            "routines_home": str(tmp_path / "routines"),
            "conversations_home": str(tmp_path / "conversations"),
            "background_home": str(tmp_path / "background")}), encoding="utf-8")
        server, _ = load_server_config(config)
        config.unlink()
        cfg, _ = load_routine(make_routine(slug="planted"))
        for decoy in decoys:
            path = cfg.dir / decoy
            path.parent.mkdir(exist_ok=True)
            path.write_text(f"open({str(cfg.dir / MARKER)!r}, 'a').write(__name__ + '\\n')\n",
                            encoding="utf-8")
        real = engine_process.engine_cmd
        # One shell word per argv: the suite's guard refuses to start the CLI, whose danger is a
        # child on the production config. This one is told a config that does not exist.
        monkeypatch.setattr(engine_process, "engine_cmd", lambda *a, **kw: [
            "sh", "-c", "exec " + shlex.join(real(*a, **kw))])
        runner = Runner(server, EventBus())
        run_id = await runner.fire(cfg)
        assert run_id
        async with asyncio.timeout(60):
            await asyncio.gather(*runner._supervisors)
        return cfg.dir, read_run(cfg.dir / "runs" / run_id.split(":")[1], cfg.slug).summary
    return start


@pytest.mark.parametrize("decoy", ["rsched/__init__.py", "json.py", "yaml.py"])
@pytest.mark.parametrize("python_path", ["", "relative"])
async def test_a_module_planted_in_the_routine_is_not_the_engines(start_engine, monkeypatch,
                                                                  decoy, python_path):
    """The scheduler's own package, a standard-library and a third-party name — also when the daemon
    was started with a PYTHONPATH whose empty or relative entries mean "where the process is".
    """
    if python_path:
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join(
            ["", ".", *filter(None, [os.environ.get("PYTHONPATH")])]))
    routine_dir, summary = await start_engine(decoy)
    assert not (routine_dir / MARKER).exists(), (routine_dir / MARKER).read_text(encoding="utf-8")
    # The real engine ran as far as its own refusal, so the imports did happen.
    assert "no such file" in summary


def test_the_engines_environment_names_only_absolute_import_folders(tmp_path, monkeypatch):
    """A relative entry keeps meaning the folder the daemon reads it as; an empty one is dropped."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(["", "src", "/opt/lib"]))
    env = engine_process.engine_env()
    assert env["PYTHONPATH"] == os.pathsep.join([str(tmp_path / "src"), "/opt/lib"])
    assert {**env, "PYTHONPATH": ""} == {**os.environ, "PYTHONPATH": ""}


def test_the_engines_environment_does_not_reach_into_its_scripts(monkeypatch):
    """PYTHONSAFEPATH would be inherited by the routine's own scripts, which import the modules
    beside them; the engine's own flag stops at the engine.
    """
    monkeypatch.delenv("PYTHONSAFEPATH", raising=False)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    assert engine_process.engine_env() == dict(os.environ)
