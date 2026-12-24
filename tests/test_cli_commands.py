"""The CLI command surface (`rsched.cli`, each cmd_*): exit codes, printed diagnostics, and the disk
effects each command promises — the renderer half lives in test_cli.py. Everything runs
hermetic: load_server_config is monkeypatched to tmp homes, LLM boundaries are canned.
"""

import ast
from pathlib import Path
from types import SimpleNamespace

import yaml

from helpers import declare_outcome
from rsched.cli import library, live_runs, main, run, validate
from rsched.core.paths import atomic_write_json


def _args(**kw):
    return SimpleNamespace(**kw)


# ---- validate ---------------------------------------------------------------------------


def test_validate_reports_ok_and_problems(cli_server, make_routine, capsys):
    declare_outcome(make_routine(slug="good"))
    broken = make_routine(slug="broken")
    raw = yaml.safe_load((broken / "routine.yaml").read_text(encoding="utf-8"))
    raw["description"] = ""
    raw["budgets"] = {"max_turns": 5, "made_up_budget": 1}
    (broken / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")

    assert validate.cmd_validate(_args(routine="good")) == 0
    out = capsys.readouterr().out
    assert "good: ok" in out

    assert validate.cmd_validate(_args(routine=None)) == 1      # sweeps every routine dir
    out = capsys.readouterr().out
    assert "broken: PROBLEMS" in out
    assert "made_up_budget" in out and "description is empty" in out
    assert "good: ok" in out                                # the healthy one still listed


def test_validate_says_the_catalog_was_unreadable_rather_than_calling_every_role_stale(
        cli_server, make_routine, capsys):
    """A membership test against an EMPTY catalog fails for everyone, so a jailed `validate` —
    which cannot read secrets.env and therefore composes no catalog — called every routine
    PROBLEMS over model names the instance really serves; a check that cannot establish its fact
    says so once at the top and asserts nothing per routine.
    """
    assert not cli_server.models                       # the fixture composes no catalog
    d = make_routine(slug="named")
    raw = yaml.safe_load((d / "routine.yaml").read_text(encoding="utf-8"))
    raw["models"] = {"main": "Opus", "tool_call": "Sonnet"}
    (d / "routine.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    declare_outcome(d)

    assert validate.cmd_validate(_args(routine="named")) == 0
    out = capsys.readouterr().out
    assert "not in the model catalog" not in out       # the false accusation is gone
    assert "model names not checked" in out             # and the reason is said once
    assert "named: ok" in out


# ---- abort ------------------------------------------------------------------------------


def test_abort_paths(cli_server, make_routine, capsys):
    d = make_routine(slug="abortee")

    # no active run → exit 1 with a human answer, not a stack trace
    assert live_runs.cmd_abort(_args(run_id="abortee")) == 1
    assert "no active run" in capsys.readouterr().err

    # active run with a dead pid → the abort is reported failed (exit 1), naming the run
    run_dir = d / "runs" / "20260716-200000"
    run_dir.mkdir(parents=True)
    atomic_write_json(run_dir / "status.json", {
        "run_id": "abortee:20260716-200000", "state": "running", "pid": 999_999_999,
        "started": "20260716-200000", "updated": "2026-07-16T20:00:00+00:00",
        "turn": 1, "usage": {}, "elapsed_s": 1})
    assert live_runs.cmd_abort(_args(run_id="abortee")) == 1
    assert "abortee:20260716-200000" in capsys.readouterr().err


def test_abort_of_a_finished_run_signals_nothing(cli_server, make_routine, capsys):
    """A finished run's status.json keeps the pid it ran under, and the OS hands pids out
    again. Naming such a run explicitly used to SIGTERM whatever process group holds that pid
    now — here a stand-in for the recycled pid, which must survive the call."""
    import subprocess

    d = make_routine(slug="done")
    stranger = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        run_dir = d / "runs" / "20260716-200000"
        run_dir.mkdir(parents=True)
        atomic_write_json(run_dir / "status.json", {
            "run_id": "done:20260716-200000", "state": "finished", "outcome": "ok",
            "pid": stranger.pid, "started": "20260716-200000",
            "updated": "2026-07-16T20:00:00+00:00", "turn": 3, "usage": {}, "elapsed_s": 9})
        assert live_runs.cmd_abort(_args(run_id="done:20260716-200000")) == 1
        assert "not active" in capsys.readouterr().err
        assert stranger.poll() is None                       # the stranger was never signalled
    finally:
        stranger.kill()
        stranger.wait()


def test_abort_of_a_malformed_run_id_is_a_usage_error(cli_server, capsys):
    assert live_runs.cmd_abort(_args(run_id="abortee:yesterday")) == 2
    err = capsys.readouterr().err
    assert "malformed run id" in err and "Traceback" not in err


# ---- lint -------------------------------------------------------------------------------


def test_lint_seed_clean_then_flags_junk(cli_server, capsys):
    assert library.cmd_lint(_args(target=None, libraries_home=None)) == 0            # the shipped seeds must lint clean
    assert "PROBLEMS" not in capsys.readouterr().out

    junk = cli_server.libraries_home / "workflows" / "junk-flow.py"
    junk.write_text("print('not a workflow')\n", encoding="utf-8")
    assert library.cmd_lint(_args(target=None, libraries_home=None)) == 1
    out = capsys.readouterr().out
    assert "junk-flow" in out and "PROBLEMS" in out

    assert library.cmd_lint(_args(target="no-such-name", libraries_home=None)) == 0  # filter excludes the bad file
    junk.unlink()


# ---- scaffold ---------------------------------------------------------------------------


def test_scaffold_creates_a_runnable_routine(cli_server, capsys):
    """No endpoints configured → decompose falls back to the verbatim pattern; the routine
    still lands complete: recipe with its Done when, rules, config, tuning."""
    rc = library.cmd_scaffold(_args(slug="scaffed", name="", workflow="general-task",
                                instruction_file=None, cron="0 7 * * *", tz="Europe/Berlin",
                                description="a scaffold test", tag=["t1", "t2"],
                                read_root=None, write_root=None))
    assert rc == 0
    d = cli_server.routines_home / "scaffed"
    assert (d / "main.md").exists() and (d / "routine.yaml").exists()
    assert (d / "tuning.yaml").exists()                     # deliberation rides every scaffold
    assert "## Done when" in (d / "main.md").read_text(encoding="utf-8")

    rc = library.cmd_scaffold(_args(slug="scaffed2", name="", workflow="no-such-pattern",
                                instruction_file=None, cron="", tz="Europe/Berlin",
                                description="", tag=None, read_root=None, write_root=None))
    assert rc == 2                                          # unknown pattern → error, no dir
    assert "no-such-pattern" in capsys.readouterr().err
    assert not (cli_server.routines_home / "scaffed2").exists()


def test_scaffold_refuses_a_zone_no_routine_can_load(cli_server, capsys):
    """`--tz` was written into routine.yaml unchecked, so a typo made a routine whose own
    config refused its schedule's zone at every load — and fired on another clock."""
    rc = library.cmd_scaffold(_args(slug="scaffed4", name="", workflow="general-task",
                                instruction_file=None, cron="0 7 * * *", tz="Europe/Berlinn",
                                description="", tag=None, read_root=None, write_root=None))
    assert rc == 2
    assert "Europe/Berlinn" in capsys.readouterr().err
    assert not (cli_server.routines_home / "scaffed4").exists()


def test_scaffold_reports_an_unreadable_instruction_file(cli_server, tmp_path, capsys):
    """A directory (or an unreadable file) given as --instruction-file is a usage error with a
    message, like a missing one — not an IsADirectoryError traceback."""
    rc = library.cmd_scaffold(_args(slug="scaffed3", name="", workflow="general-task",
                                instruction_file=str(tmp_path), cron="", tz="Europe/Berlin",
                                description="", tag=None, read_root=None, write_root=None))
    assert rc == 2
    err = capsys.readouterr().err
    assert err.startswith("error:") and "Traceback" not in err
    assert not (cli_server.routines_home / "scaffed3").exists()


# ---- run-once ---------------------------------------------------------------------------


def test_run_once_exit_codes_and_event_stream(cli_server, make_routine, scripted, capsys):
    from scripted_endpoint import finish, write_file

    assert run.cmd_run_once(_args(routine="missing", model=None, effort=None, quiet=True)) == 2
    assert "missing routine.yaml" in capsys.readouterr().err

    make_routine(slug="oncer")
    scripted([write_file("state/probe.txt", content="x", say="Probing the state dir."),
              finish(status="ok", summary="all done")])
    rc = run.cmd_run_once(_args(routine="oncer", model=None, effort=None, quiet=False))
    assert rc == 0                                          # ok → exit 0
    captured = capsys.readouterr()
    assert "Probing the state dir." in captured.out         # the live event stream rendered
    assert "run dir:" in captured.err

    make_routine(slug="failer")
    scripted([finish(status="failed", summary="could not")])
    assert run.cmd_run_once(_args(routine="failer", model=None, effort=None, quiet=True)) == 1


# ---- main() dispatch --------------------------------------------------------------------


def test_main_parses_and_dispatches(cli_server, make_routine, capsys):
    declare_outcome(make_routine(slug="viamain"))
    assert main(["validate", "viamain"]) == 0
    assert "viamain: ok" in capsys.readouterr().out


def test_every_command_reads_the_config_through_one_seam():
    """`cli_server` patches `instance.load_server_config`; a command that loaded the config any
    other way would answer about the production instance from inside this suite. `run` may load
    the file `engine-run` was handed — with a path, never the default."""
    import rsched.cli

    bare = {path.name for path in Path(rsched.cli.__file__).parent.glob("*.py")
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Call) and not node.args
            and getattr(node.func, "id", getattr(node.func, "attr", "")) == "load_server_config"}
    assert bare == {"instance.py"}
