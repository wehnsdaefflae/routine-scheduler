"""Why a fire starts no run: one place decides and words the refusal, no run directory is left
behind, and a refusal nobody asked for by hand is on the health stream.
"""

import json

import pytest
import yaml

from daemon_builders import HOLDS, settled, stub_engine, until
from helpers import abort_live, health_events, live, tmp_server
from rsched.config import ModelConfig, load_routine, rolechecks
from rsched.daemon.events import EventBus
from rsched.daemon.runner import Runner


@pytest.fixture
def runner(tmp_path, monkeypatch):
    """A runner whose engines hold, over a catalog of two models."""
    stub_engine(monkeypatch, HOLDS)
    server = tmp_server(tmp_path, create=False)
    server.models = {n: ModelConfig(name=n, endpoint="e", model=n)
                     for n in ("Sonnet medium", "Sonnet high")}
    return Runner(server, EventBus())


def _routine(make_routine, slug, **roles):
    """A routine whose config stores these model roles, as the console's picker writes them."""
    d = make_routine(slug=slug)
    if roles:
        raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
        (d / "routine.yaml").write_text(yaml.safe_dump({**raw, "models": roles}),
                                        encoding="utf-8")
    cfg, _ = load_routine(d)
    assert cfg is not None
    return cfg


def _refusals(runner, slug):
    return health_events(runner.server.routines_home, routine=slug, event="fire_refused")


@pytest.mark.parametrize(("second", "recorded"), [("schedule", True), ("trigger", False),
                                                  ("manual", False)])
async def test_only_a_scheduled_overrun_is_put_on_the_health_stream(make_routine, runner, second,
                                                                    recorded):
    """A routine refused fire after fire is going dark, and nothing else would say so; an overrun
    somebody or something asked for is ordinary."""
    cfg = _routine(make_routine, "overfirer")
    assert await runner.fire(cfg, reason="schedule") is not None
    await until(lambda: live(runner, "overfirer").proc)
    assert await runner.fire(cfg, reason=second) is None
    events = _refusals(runner, "overfirer")
    assert len(events) == recorded
    if recorded:
        assert events[0]["run_id"] == "" and "overrun" in events[0]["detail"]
    await abort_live(runner, "overfirer")
    await settled(runner)


@pytest.mark.parametrize("reason", ["schedule", "manual", "trigger", "lane", "schedule_once"])
async def test_a_role_naming_an_absent_model_refuses_every_fire_and_records_each(
        make_routine, runner, reason):
    """The run would die on its first turn, so it is refused before a run directory exists; no
    route can start this routine until somebody fixes the name, so each refusal says where."""
    cfg = _routine(make_routine, "staler", main="Sonnet")
    assert await runner.fire(cfg, reason=reason) is None
    assert not runner.is_active("routines", "staler")
    assert not list((cfg.dir / "runs").glob("*"))
    [event] = _refusals(runner, "staler")
    assert event["run_id"] == ""
    for said in ("models.main 'Sonnet'", "not in the model catalog", "Settings"):
        assert said in event["detail"]


async def test_a_role_the_run_may_never_resolve_does_not_refuse_the_fire(make_routine, runner):
    """The refusal must not cost more than the failure it prevents; `validate` still names it."""
    cfg = _routine(make_routine, "reorgish", main="Sonnet medium", uncensored="gone")
    assert runner.fire_blocker(cfg) is None
    assert "models.uncensored" in rolechecks.roles_problem(runner.server, cfg.models)


@pytest.mark.parametrize("roles", [{}, {"main": "Sonnet medium", "tool_call": "Sonnet high"}])
async def test_a_routine_with_servable_roles_or_none_fires(make_routine, runner, roles):
    cfg = _routine(make_routine, "fine", **roles)
    assert await runner.fire(cfg, reason="schedule") is not None
    assert runner.is_active("routines", "fine")
    await abort_live(runner, "fine")
    await settled(runner)


async def test_the_blocker_names_the_cause_a_caller_would_otherwise_invent(make_routine, runner):
    """`fire` answers only None, so the console words its refusal from here: the cause that is
    true, with the operator's own switch first and a drain before a live run."""
    cause, why = runner.fire_blocker(_routine(make_routine, "stale", main="Sonnet"))
    assert cause == "stale_role" and "models.main 'Sonnet'" in why
    cfg = _routine(make_routine, "servable", main="Sonnet medium")
    assert runner.fire_blocker(cfg) is None
    run_id = await runner.fire(cfg)
    cause, why = runner.fire_blocker(cfg)
    assert cause == "overrun" and run_id in why
    runner.draining = True
    assert runner.fire_blocker(cfg)[0] == "draining"
    cfg.enabled = False
    assert runner.fire_blocker(cfg)[0] == "disabled"
    await abort_live(runner, "servable")
    await settled(runner)


def _in_the_machine(make_routine, slug):
    return _with(make_routine(slug=slug), isolation="vm")


def _with(d, **config):
    raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    (d / "routine.yaml").write_text(yaml.safe_dump({**raw, **config}), encoding="utf-8")
    cfg, _ = load_routine(d)
    assert cfg is not None
    return cfg


@pytest.mark.parametrize("reason", ["schedule", "manual", "trigger", "lane", "conversation"])
async def test_a_routine_set_to_the_machine_is_refused_never_run_in_the_jail(make_routine, runner,
                                                                             reason):
    """Its operator chose the machine as a protection, so there is no weaker place to start it in.
    The refusal comes before a run directory exists and says which setting asked for it."""
    cfg = _in_the_machine(make_routine, "contained")
    assert await runner.fire(cfg, reason=reason) is None
    assert not runner.is_active("routines", "contained")
    assert not list((cfg.dir / "runs").glob("*"))
    cause, why = runner.fire_blocker(cfg)
    assert cause == "isolation" and "`isolation: vm`" in why
    [event] = _refusals(runner, "contained")
    assert why in event["detail"]


async def test_a_run_begun_in_the_jail_is_not_resumed_there_once_its_routine_left_it(make_routine,
                                                                                    runner):
    cfg = _in_the_machine(make_routine, "moved")
    (cfg.dir / "runs" / "20260101-000000").mkdir(parents=True)
    assert "`isolation: vm`" in runner.resume_blocker(cfg, "20260101-000000")
    assert await runner.resume(cfg, "20260101-000000") is None
    assert not runner.is_active("routines", "moved")


async def test_an_unreadable_network_rule_is_named_as_the_reason(make_routine, runner):
    runner.server.machine_network = None
    _, why = runner.fire_blocker(_in_the_machine(make_routine, "unruled"))
    assert "machine_network" in why


@pytest.mark.parametrize("reason", ["detached", "lane"])
@pytest.mark.parametrize("config", [{"isolation": "vm"}, {"models": {"main": "gone"}}])
async def test_the_standing_refusal_of_a_retried_fire_is_filed_once(make_routine, runner, config,
                                                                    reason):
    """A background task's request and a lane's next member are retried at every tick, seconds
    apart, until the config changes: an event for each would bury the stream."""
    cfg = _with(make_routine(slug="bg-1"), **config)
    for _ in range(3):
        assert await runner.fire(cfg, reason=reason) is None
    assert len(_refusals(runner, "bg-1")) == 1


async def test_a_draining_daemon_starts_no_run(make_routine, runner):
    runner.draining = True
    cfg = _routine(make_routine, "late")
    assert await runner.fire(cfg) is None
    assert runner.active == {} and not list((cfg.dir / "runs").glob("*"))


def test_active_states_reads_each_live_runs_status(make_routine, runner):
    """What a pending restart decides on; a background task counts like any other run."""
    from rsched.daemon.active_runs import ActiveRun
    for home, state in (("routines", "waiting_user"), ("background", "running")):
        run_dir = make_routine(slug=f"in-{home}") / "runs" / "ts"
        run_dir.mkdir(parents=True)
        (run_dir / "status.json").write_text(json.dumps({"state": state}))
        run = ActiveRun(slug="r", run_id="r:ts", run_ts="ts", run_dir=run_dir, home=home)
        assert run.background is (home == "background")
        runner.active[home, "r"] = run
    assert sorted(runner.active_states()) == ["running", "waiting_user"]
