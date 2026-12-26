"""Nothing the daemon needs to exit is imported for the first time on the way out: a deploy replaces
the files under the running process, so a module first imported there is the NEW one, loaded against
the OLD packages in memory, and its ImportError skips the rest of the shutdown.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import rsched
from rsched.engine.memory import notes
from servers import make_test_server

SRC = Path(rsched.__file__).parent
RULE = "evidence-discipline"
LINE = "the daemon went down while this run was mid-work"

#: Deferred imports of modules the daemon has not loaded, in functions only an engine process runs.
ENGINE_ONLY = {
    "rsched.engine.asks.grantoverlay._received_secret": "asked on a live run's observation",
    "rsched.engine.children.build.build_child": "a child run is built by its parent's engine",
    "rsched.engine.children.runtree.inject_message": "a run speaking into its own tree",
    "rsched.engine.loop.history.replay_messages": "a resume, in the engine it started",
    "rsched.engine.loop.switches._adopt": "a live loop adopting a switched model",
    "rsched.engine.observations.outcome._callee_source": "asked on a live run's observation",
}

#: The real daemon in miniature: build the app, forbid every further import of the package, serve
#: under uvicorn, and exit by a signal. argv: config, record file, how to exit.
DAEMON = """
import asyncio, importlib.abc, json, signal, sys, threading
from pathlib import Path
from types import SimpleNamespace

import uvicorn

from rsched.config import load_server_config
from rsched.daemon import restart, scheduler
from rsched.web.app import create_app

config, record, how = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
server, _ = load_server_config(config)
scheduler.TICK_S = 0.05
restart.RESTART_IDLE_S = 0
app = create_app(server)
found = {"exiting": False, "package": [], "at_exit": []}

class Guard(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        # a worker thread still finishing its own work is not the exit
        if found["exiting"] and threading.current_thread() is threading.main_thread():
            found["at_exit"].append(name)
        if name.split(".")[0] == "rsched":
            found["package"].append(name)
            raise ImportError(f"{name}: the file on disk is another build's")
        return None

sys.meta_path.insert(0, Guard())
if how == "sigterm":        # a run is live, so the restart hook has work
    run_dir = next((server.routines_home / "cutr" / "runs").iterdir())
    app.state.runner.active[("routines", "cutr")] = SimpleNamespace(
        run_id=f"cutr:{run_dir.name}", run_ts=run_dir.name, run_dir=run_dir)

real_handle_exit = uvicorn.Server.handle_exit
def handle_exit(self, sig, frame):
    found["exiting"] = True
    real_handle_exit(self, sig, frame)
uvicorn.Server.handle_exit = handle_exit

class Ready(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets)
        if how == "sigterm":
            asyncio.get_running_loop().call_later(0.05, signal.raise_signal, signal.SIGTERM)
        else:
            path = restart.sentinel_path(server)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}")

signal.signal(signal.SIGTERM, lambda *_: None)     # uvicorn re-raises it once it has shut down
served = Ready(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
served.run()
found["clean"] = served.started and not served.lifespan.should_exit
record.write_text(json.dumps(found))
"""


@pytest.fixture
def instance(tmp_path, make_routine) -> Path:
    """A server whose one routine holds a rule with a restart assist, and has a run on disk."""
    routine = make_routine(slug="cutr")
    cfg = yaml.safe_load((routine / "routine.yaml").read_text(encoding="utf-8"))
    (routine / "routine.yaml").write_text(yaml.safe_dump({**cfg, "rules": [RULE]}),
                                          encoding="utf-8")
    run_dir = routine / "runs" / "20261031-140002"
    run_dir.mkdir(parents=True)
    (run_dir / "status.json").write_text(
        json.dumps({"run_id": "cutr:20261031-140002", "state": "running", "turn": 7}),
        encoding="utf-8")
    server = make_test_server(tmp_path, conversations_home=str(tmp_path / "conversations"),
                              background_home=str(tmp_path / "background"))
    server.rules_home.mkdir(parents=True, exist_ok=True)
    (server.rules_home / f"{RULE}.md").write_text(
        "---\nassists:\n  - id: on-exit\n    moment: restart\n"
        "    predicate: work-cut-by-daemon-exit\n    payload: note\n"
        f"    line: {LINE}\ntags: [reporting]\n---\n# rule: {RULE} — claims\n", encoding="utf-8")
    return tmp_path


def _serve(instance: Path, how: str) -> dict:
    script, record = instance / "daemon.py", instance / "record.json"
    script.write_text(DAEMON, encoding="utf-8")
    # A scheduler that boots reaps and resumes the runs under its homes, and conftest's redirection
    # of `~` stops at this process: a home of its own keeps every default off the live instance.
    home = instance / "daemon-home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "RSCHED_NO_SCHEDULER"} | {"HOME": str(home)}
    done = subprocess.run(
        [sys.executable, str(script), str(instance / "config.yaml"), str(record), how],
        capture_output=True, text=True, timeout=90, env=env, check=False)
    assert record.exists(), done.stderr[-4000:]
    return {**json.loads(record.read_text(encoding="utf-8")), "stderr": done.stderr}


@pytest.mark.slow     # serves the real app in a process of its own and waits for its exit
@pytest.mark.parametrize("how", ["sigterm", "sentinel"])
def test_an_exit_imports_nothing_for_the_first_time(instance, how):
    """Both ways out: a deploy's SIGTERM under a live run, and the restart sentinel, which the
    scheduler's own tick turns into the same signal."""
    found = _serve(instance, how)
    assert found["exiting"], found
    assert found["package"] == [], found["stderr"][-4000:]
    assert found["at_exit"] == []
    assert found["clean"], found["stderr"][-4000:]
    mark = json.loads((instance / "routines" / ".control" / "shutdown.mark").read_text("utf-8"))
    if how == "sigterm":
        assert mark["reason"] == "external shutdown (SIGTERM)"
        assert LINE in notes.tail(instance / "routines" / "cutr")     # the restart hook ran
    else:
        assert mark["reason"] == "self-update restart"


def _deferred(module: str, path: Path, known: set[str]) -> set[tuple[str, str]]:
    """(function, package module) of every import a function body defers."""
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    found = set()

    def names(node: ast.Import | ast.ImportFrom) -> list[str]:
        if isinstance(node, ast.Import):
            return [alias.name for alias in node.names]
        base = importlib.util.resolve_name("." * node.level + (node.module or ""),
                                           package) if node.level else str(node.module)
        return [full if (full := f"{base}.{alias.name}") in known else base
                for alias in node.names]

    def visit(node: ast.AST, functions: tuple[str, ...]) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            functions = (*functions, f"{module}.{node.name}")
        elif isinstance(node, ast.Import | ast.ImportFrom):
            found.update((function, name) for function in functions
                         for name in names(node) if name in known)
        elif isinstance(node, ast.expr):
            return                          # no import inside an expression
        for child in ast.iter_child_nodes(node):
            visit(child, functions)

    visit(ast.parse(path.read_text(encoding="utf-8")), ())
    return found


@pytest.mark.slow     # waits for a fresh interpreter to import the whole app
def test_a_built_app_has_loaded_every_module_the_daemon_defers():
    """The branches no exit above takes: an import deferred anywhere in what the daemon loads must
    name a module that building the app already loaded."""
    listed = subprocess.run(
        [sys.executable, "-c", "import sys, rsched.web.app; print(*sys.modules, sep='\\n')"],
        capture_output=True, text=True, timeout=60, check=True).stdout.split()
    paths = {".".join(("rsched", *p.relative_to(SRC).with_suffix("").parts))
             .removesuffix(".__init__"): p for p in SRC.rglob("*.py")}
    loaded = set(listed) & set(paths)
    assert "rsched.engine.assists.restart_hook" in loaded
    late = {(function, target) for module in loaded
            for function, target in _deferred(module, paths[module], set(paths))
            if target not in loaded}
    unexplained = sorted(f"{function} -> {target}" for function, target in late
                         if function not in ENGINE_ONLY)
    assert not unexplained, ("import these at module level: a deploy may have replaced the file by "
                             "the time the daemon reaches them:\n  " + "\n  ".join(unexplained))
    assert {function for function, _ in late} == set(ENGINE_ONLY), "drop the entries now unused"
