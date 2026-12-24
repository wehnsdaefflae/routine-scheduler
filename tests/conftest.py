"""Shared FIXTURES and the suite's session hooks — and nothing a test imports: the plain
builders live in modules of their own (`scripted_endpoint`, `servers`, `run_builders`,
`helpers`, …), so this file holds what needs pytest to inject it.

`scripted` wires the ScriptedEndpoint (tests/scripted_endpoint.py) — the engine's main test
harness — into run_routine: it replays a queue of canned replies (dict = action, str = raw
text, Exception = raised, callable = side-effect hook returning any of those) for every
completion call."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# Three knobs, each cleared by the test that pins the real path: the lifespan's docs build
# (teardown per app test, test_docs_build), the endpoint retry backoff clock (the 3-try
# LOGIC stays, test_with_retries_backoff), and the post-run review leg — one more model call a
# scripted run's reply list never wrote (engine/finish/reviewleg.py, test_review_leg).
os.environ.setdefault("RSCHED_SKIP_DOCS_BUILD", "1")
os.environ.setdefault("RSCHED_RETRY_BASE_DELAY", "0.01")
os.environ.setdefault("RSCHED_SKIP_REVIEW_LEG", "1")

import pytest
import yaml

import browsersource
import memgate

# The shared builders are ordinary modules the tests import, and pytest rewrites the asserts
# of test modules and conftests only: registered here, before any of them is imported, a
# failing assert inside a builder still reports its operands like one written in the test.
_HERE = Path(__file__).parent
pytest.register_assert_rewrite(*sorted(
    name for name in [*(p.stem for p in _HERE.glob("*.py")),
                      *(f"ui.{p.stem}" for p in (_HERE / "ui").glob("*.py"))]
    if not name.rpartition(".")[2].startswith(("test_", "conftest")) and name not in sys.modules))

# The suite's two floors, discovered by pytest from these imports: no write into the LIVE
# instance or spawn of this package's CLI (F394), and no observation a test makes unrendered.
from production_guard import _no_production_writes  # noqa: E402, F401
from render_guard import _every_observation_renders  # noqa: E402, F401
from rsched.config import ServerConfig  # noqa: E402
from scripted_endpoint import WORKFLOW_MD, ScriptedEndpoint, ScriptedRegistry  # noqa: E402
from servers import LIBRARY_SEED, authed_client, make_test_server  # noqa: E402


def _static_is_dirty() -> bool:
    """Does the working tree carry an uncommitted change under `static/`?"""
    import subprocess

    try:
        out = subprocess.run(["git", "status", "--porcelain", "--", "static"],
                             cwd=ROOT,
                             capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(out.stdout.strip())


def pytest_terminal_summary(terminalreporter) -> None:
    """Name the safety net that did not run."""
    expr = getattr(terminalreporter.config.option, "markexpr", "") or ""
    if "not ui" not in expr.replace("  ", " "):
        return
    w = terminalreporter
    w.write_sep("-", "the browser suite did not run")
    w.write_line('  -m ui   the browser suite      -m ""   everything, which ships a release')
    # Both launch a Chromium per xdist worker, so they run in compose `uitest`: beside the daemon
    # a browser suite shares its memory cgroup, and the OOM killer takes the DAEMON.
    w.write_line("  Both launch a browser per worker, so they run in the `uitest` container, in a")
    w.write_line("  memory cgroup of their own — never in the engine container, beside the daemon:")
    w.write_line("    docker compose exec uitest /opt/rsched-venv/bin/python -m pytest -q -m ui")
    if _static_is_dirty():
        w.write_line("")
        w.write_line("  static/ HAS UNCOMMITTED CHANGES and none of them were exercised.",
                     yellow=True, bold=True)


def pytest_xdist_auto_num_workers(config) -> int:
    """What `-n auto` means for THIS suite — `browsersource.auto_workers` decides it, since the
    cores/memory/browser reasoning and both ceilings live there."""
    return browsersource.auto_workers(os.cpu_count() or 4,
                                      getattr(config.option, "markexpr", ""))


#: The interpreter the engine image runs (`FROM python:3.12-…` in the Dockerfile), pinned for
#: the host by `.python-version`; tests/test_policy.py keeps the two in step.
ROOT = Path(__file__).resolve().parents[1]
PINNED_PYTHON = (ROOT / ".python-version").read_text(encoding="utf-8").strip()


def _refuse_foreign_evidence() -> None:
    """A run on another minor version, or one importing `rsched` from ANOTHER checkout, is no
    evidence about this tree, so it does not start. The venv's editable path pins the MAIN
    checkout, so a worktree without `PYTHONPATH=<tree>/src` would test main and report it (F946).
    """
    running = f"{sys.version_info.major}.{sys.version_info.minor}"
    if running != PINNED_PYTHON:
        pytest.exit(f"the tests run on Python {running}, the engine on {PINNED_PYTHON} "
                    "(.python-version): `uv sync` rebuilds the venv on the pinned version",
                    returncode=4)
    loaded, src = Path(sys.modules["rsched"].__file__ or "").resolve(), ROOT / "src"
    if not loaded.is_relative_to(src):
        pytest.exit(f"`rsched` is imported from {loaded.parent}, not from this tree's {src}: "
                    f"run with PYTHONPATH={src}", returncode=4)


def pytest_configure(config) -> None:
    """Distribute by GROUP whenever the browser tests are in the selection."""
    _refuse_foreign_evidence()
    markexpr = (getattr(config.option, "markexpr", "") or "").replace("  ", " ")
    if memgate.should_wait(config):          # the controller waits; workers and stubs do not
        memgate.wait_for_config(config, markexpr)   # by what it starts, worker COUNT included
    if "not ui" in markexpr:
        return
    if hasattr(config, "workerinput"):
        config.option.loadgroup = True   # a worker's own `dist` is always "no"
        return
    if getattr(config.option, "dist", "no") == "no":
        return                           # `-n0`: nothing to distribute
    config.option.dist = "loadgroup"


@pytest.fixture(autouse=True)
def _hermetic_home(tmp_path, monkeypatch):
    """Tests must NEVER touch the real ~/routines: a bare ServerConfig() defaults its
    routines_home to expand("~/routines"), where engine/daemon code logs health events. Every
    "~" expansion in rsched.config (field defaults + HomePath validation, both resolved at call
    time) is redirected into this test's tmp dir.
    """
    from rsched.core import paths as _paths
    fake_home = tmp_path / "hermetic-home"
    real = _paths.expand
    def expand(v):
        s = str(v)
        if s == "~" or s.startswith("~/"):
            return fake_home / s[2:] if len(s) > 1 else fake_home
        return real(v)
    # the config package resolves `expand` at call time in TWO modules (field defaults
    # in server.py, the HomePath validator in lenient.py) — patch both
    monkeypatch.setattr("rsched.config.lenient.expand", expand)
    monkeypatch.setattr("rsched.config.server.expand", expand)
    monkeypatch.setenv("RSCHED_CONFIG", str(fake_home / ".config/routine-scheduler/config.yaml"))
    monkeypatch.setenv("RSCHED_DOCS_DIR", str(fake_home / ".cache/routine-scheduler/docs"))
    monkeypatch.setenv("XDG_STATE_HOME", str(fake_home / ".local/state"))


@pytest.fixture(autouse=True)
def _failover_reset():
    """The failover cooldown registry is process-global by design (one engine subprocess =
    one run tree); in the one long-lived pytest process it must not leak between tests."""
    from rsched.endpoints import failover
    failover.reset()
    yield
    failover.reset()


@pytest.fixture
def api_client(tmp_path):
    """(TestClient, tmp_path) over a hermetic app: tmp homes, bearer auth TEST_TOKEN, a dummy
    endpoint + one-model catalog as the system model, no scheduler. The shared base for the
    web-API test files — each layers its own routines/monkeypatches on top."""
    with authed_client(make_test_server(tmp_path)) as c:
        yield c, tmp_path


@pytest.fixture
def make_routine(tmp_path):
    def _make(slug: str = "testr", *, budgets: dict | None = None,
              workflow_md: str = WORKFLOW_MD, kind: str = "",
              instruction: str | None = None) -> Path:
        d = tmp_path / "routines" / slug
        (d / "state").mkdir(parents=True)
        (d / "inbox").mkdir()
        cfg = {
            "name": f"Test {slug}", "slug": slug, "enabled": True,
            "description": "A test routine.",
            **({"kind": kind} if kind else {}),
            "schedule": {"cron": "0 7 * * 1", "tz": "Europe/Berlin"},
            "workflow": {"library_slug": "test-flow", "library_commit": "abc123"},
            "budgets": {"max_turns": 10, "max_wall_clock_min": 5, "max_total_tokens": 100_000,
                        "max_child_runs": 2, "max_child_depth": 1, "ask_timeout_min": 1,
                        **(budgets or {})},
        }
        (d / "routine.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
        if instruction is not None:   # real routines don't persist a seed; wizard-shaped tests do
            (d / "instruction.md").write_text(instruction, encoding="utf-8")
        (d / "main.md").write_text(workflow_md, encoding="utf-8")   # the routine's materialized recipe
        (d / "LEDGER.md").write_text("# LEDGER — routine created for tests\n\n",
                                     encoding="utf-8")
        return d

    return _make


@pytest.fixture
def scripted(monkeypatch):
    """Returns a factory: scripted([replies]) → ScriptedEndpoint wired into run_routine
    (runtime.EndpointRegistry is monkeypatched) with fast polling."""
    import rsched.engine.actions.actionroute as actionroute_mod
    import rsched.engine.loop.loop as loop_mod
    import rsched.engine.loop.runtime as runtime_mod

    # BOTH readers of the constant. loop imports POLL_S for the pause gate and the reminder
    # ops; actionroute imports its own bound name and passes it to every blocking wait there
    # is — ask, the three authoring approvals, the two call-time secret gates and the child
    # `wait`. Patching only the loop left all of those ticking at the production 2 s: 13
    # ask/approval-shaped tests spent 33 s per gate asleep.
    monkeypatch.setattr(loop_mod, "POLL_S", 0.02)
    monkeypatch.setattr(actionroute_mod, "POLL_S", 0.02)
    loop_mod._ABORT["flag"] = False

    def _factory(replies: list) -> ScriptedEndpoint:
        ep = ScriptedEndpoint(replies)
        monkeypatch.setattr(runtime_mod, "EndpointRegistry", lambda server: ScriptedRegistry(ep))
        return ep

    yield _factory
    loop_mod._ABORT["flag"] = False


# ---- fixtures more than one file requests ------------------------------------------------------


@pytest.fixture
def setup_gate(tmp_path, monkeypatch):
    """A routine whose run gate is one script check, on an isolated home, and the Runner that
    admits it: (cfg, server, runner). The admission tests write the script themselves."""
    from rsched.config import RoutineConfig
    from rsched.config.rungate import RunGateConfig
    from rsched.daemon.events import EventBus
    from rsched.daemon.runner import Runner

    root = tmp_path / "routines" / "gate-test"
    (root / "scripts").mkdir(parents=True)
    server = ServerConfig(routines_home=root.parent, libraries_home=tmp_path / "lib",
                          conversations_home=tmp_path / "conversations",
                          background_home=tmp_path / "background", sandbox="strict")
    # 60s, not 8: this is the deadline for tests that are not ABOUT the deadline, and a gate
    # child is a fresh interpreter importing rsched. Measured under six concurrent runs of one
    # of them, a single gate takes ~7s of a healthy box — one second of headroom, which the
    # release gate's fifteen workers spend. `test_declared_optional_and_granted_secrets[False]`
    # failed that way on 2026-09-23 and passed alone, the shape of a flake nobody diagnoses.
    # The tests that DO exercise the deadline set their own (1s, 2s), so nothing here
    # weakens them; a genuinely hung gate still trips this.
    cfg = RoutineConfig(slug=root.name, dir=root,
                        run_gate=RunGateConfig(enabled=True, timeout_s=60,
                                               checks=[{"kind": "script"}]))
    monkeypatch.setenv("RSCHED_CONFIG", str(tmp_path / "config.yaml"))
    return cfg, server, Runner(server, EventBus())


@pytest.fixture
def cli_server(tmp_path, monkeypatch):
    """Tmp homes wired into every cmd_* via each holding module's load_server_config seam."""
    from rsched.cli import cli, cli_census, cli_gatereplay, cli_runctl, cli_validate
    from rsched.config import load_server_config
    from rsched.daemon import cli_postdeploy
    lib = tmp_path / "library"
    for kind in ("workflows", "rules", "permissions"):
        shutil.copytree(LIBRARY_SEED / kind, lib / kind)
    homes = {f"{h}_home": str(tmp_path / h) for h in ("routines", "conversations", "background")}
    cfg = yaml.safe_dump({"token": "t", "libraries_home": str(lib), **homes})
    (cfg_path := tmp_path / "config.yaml").write_text(cfg, encoding="utf-8")
    server, problems = load_server_config(cfg_path)
    assert not problems
    (tmp_path / "routines").mkdir(exist_ok=True)
    for holder in (cli, cli_census, cli_gatereplay, cli_postdeploy, cli_runctl, cli_validate):  # EVERY
        monkeypatch.setattr(holder, "load_server_config", lambda: (server, []))
    return server


@pytest.fixture
def empty_store(monkeypatch):
    """No secrets in the store unless a test says otherwise — the readers read the live one."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)


@pytest.fixture
def reset_llm_sink():
    """The LLM-task sink is process-global (one engine subprocess, one sink); a test that sets
    one must not hand it to the next."""
    from rsched.endpoints.instrument import set_sink

    set_sink(None)
    yield
    set_sink(None)
