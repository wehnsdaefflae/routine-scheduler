"""The suite's session hooks and the FIXTURES more than one file requests — what pytest injects,
and nothing a test imports: the plain builders are modules under tests/support/, the only test
directory on the import path, and the hooks' own work is `session_hooks` there.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# Three knobs, each cleared by the tests that pin the real path: the lifespan's docs build, the
# endpoint retry backoff CLOCK (the three tries stay), and the post-run review leg — one more
# model call a scripted run's reply list never wrote (engine/finish/reviewleg.py).
os.environ.setdefault("RSCHED_SKIP_DOCS_BUILD", "1")
os.environ.setdefault("RSCHED_RETRY_BASE_DELAY", "0.01")
os.environ.setdefault("RSCHED_SKIP_REVIEW_LEG", "1")

import pytest
import yaml

import browsersource
import session_hooks

# The shared builders are ordinary modules the tests import, and pytest rewrites the asserts
# of test modules and conftests only: registered here, before any of them is imported, a
# failing assert inside a builder still reports its operands like one written in the test.
_HERE = Path(__file__).parent
pytest.register_assert_rewrite(*sorted(
    name for name in (p.stem for p in (_HERE / "support").glob("*.py"))
    if name not in sys.modules))

from policy_first import PolicyFirst  # noqa: E402

# The suite's two floors, discovered by pytest from these imports: no write into the LIVE
# instance or spawn of this package's CLI, and no observation a test makes unrendered.
from production_guard import _no_production_writes  # noqa: E402, F401
from render_guard import _every_observation_renders  # noqa: E402, F401
from rsched.config import ServerConfig  # noqa: E402
from scripted_endpoint import WORKFLOW_MD, ScriptedEndpoint, ScriptedRegistry  # noqa: E402
from servers import LIBRARY_SEED, authed_client, make_test_server  # noqa: E402


def pytest_configure(config) -> None:
    session_hooks.configure(config)
    config.pluginmanager.register(PolicyFirst(config))


def pytest_xdist_auto_num_workers(config) -> int:
    """What `-n auto` means for THIS suite."""
    return browsersource.auto_workers(os.cpu_count() or 4,
                                      getattr(config.option, "markexpr", ""))


def pytest_terminal_summary(terminalreporter) -> None:
    session_hooks.name_the_unrun_browser_suite(terminalreporter)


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
    # no broker answers and no settings are written unless a test sets a machine up
    monkeypatch.setenv("MACHINE_CONTROL", str(fake_home / "machine-control"))
    # an instance's own checkout holds the file that names its live backup targets
    monkeypatch.setenv("RSCHED_BACKUP_SETTINGS_FILE", os.devnull)


@pytest.fixture(autouse=True)
def _one_test_process(monkeypatch):
    """The test process never splits: `engine-run` puts a guard above itself by forking
    (`core/runguard.py`), and a test that calls it in-process would go on twice. The tests of
    the guard run it in a process of their own. The run mark it exports is taken back too.
    """
    from rsched.core import leftovers, runguard
    monkeypatch.setattr(runguard, "stand_guard", lambda: None)
    monkeypatch.delenv(leftovers.RUN_MARK, raising=False)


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
    (runtime.EndpointRegistry is monkeypatched) with fast polling. What a reply may be and what
    happens when they run out is `scripted_endpoint`'s contract."""
    import rsched.engine.actions.route as route_mod
    import rsched.engine.loop.control as control_mod
    import rsched.engine.loop.loop as loop_mod
    import rsched.engine.loop.runtime as runtime_mod

    # BOTH readers of the constant: loop polls the pause gate and the reminder ops with it, route
    # passes its own bound name to every blocking wait there is. One left unpatched keeps every
    # test that waits through it ticking at the production pace.
    monkeypatch.setattr(loop_mod, "POLL_S", 0.02)
    monkeypatch.setattr(route_mod, "POLL_S", 0.02)
    control_mod._ABORT["flag"] = False

    def _factory(replies: list) -> ScriptedEndpoint:
        ep = ScriptedEndpoint(replies)
        monkeypatch.setattr(runtime_mod, "EndpointRegistry", lambda server: ScriptedRegistry(ep))
        return ep

    yield _factory
    control_mod._ABORT["flag"] = False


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
    # Generous on purpose: this is the deadline of tests that are not ABOUT the deadline, and a
    # gate child is a fresh interpreter importing rsched beside a dozen other workers. The tests
    # that exercise the deadline set their own.
    cfg = RoutineConfig(slug=root.name, dir=root,
                        run_gate=RunGateConfig(enabled=True, timeout_s=60,
                                               checks=[{"kind": "script"}]))
    monkeypatch.setenv("RSCHED_CONFIG", str(tmp_path / "config.yaml"))
    return cfg, server, Runner(server, EventBus())


@pytest.fixture
def cli_server(tmp_path, monkeypatch):
    """Tmp homes wired into every cmd_*, through the CLI's one config seam."""
    from rsched.cli import instance
    from rsched.config import load_server_config
    lib = tmp_path / "library"
    for kind in ("workflows", "rules", "permissions"):
        shutil.copytree(LIBRARY_SEED / kind, lib / kind)
    homes = {f"{h}_home": str(tmp_path / h) for h in ("routines", "conversations", "background")}
    cfg = yaml.safe_dump({"token": "t", "libraries_home": str(lib), **homes})
    (cfg_path := tmp_path / "config.yaml").write_text(cfg, encoding="utf-8")
    server, problems = load_server_config(cfg_path)
    assert not problems
    (tmp_path / "routines").mkdir(exist_ok=True)
    monkeypatch.setattr(instance, "load_server_config", lambda: (server, []))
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
