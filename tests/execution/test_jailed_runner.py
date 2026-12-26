"""The one runner behind a util, a script and a shell command: what ends a command that outlives its
deadline, how much of its output is kept, what is redacted from it, and the note for a `routine.yaml`
that changed while it ran."""

from __future__ import annotations

import sys
import time

import pytest

from rsched.core import procgroup
from rsched.execution import childenv, process, scripts, shellrun
from rsched.sandbox import sandbox
from rsched.secrets import store as secrets_store
from run_builders import git_in

PATH_ENV = {"PATH": "/usr/bin:/bin"}


@pytest.mark.slow     # waits for a one second deadline
def test_a_grandchild_that_outlives_the_deadline_is_ended_with_its_group(tmp_path):
    res = process.run_jailed(["bash", "-c", "echo started; sleep 30 & wait"],
                               env=PATH_ENV, cwd=tmp_path, timeout=1, label="the command")
    assert res.timed_out is True
    assert "started" in res.stdout                  # what was printed BEFORE the end survives
    assert "timed out after 1s (process group terminated)" in res.stderr


@pytest.mark.slow     # waits for a three second deadline
def test_a_git_inside_the_command_deletes_its_own_lock_at_the_deadline(tmp_path):
    """The deadline TERMINATES the group, because git deletes `index.lock` only in its SIGTERM
    handler and a SIGKILL would leave the lock behind. A hanging hook keeps git inside the lock; git
    is a CHILD of the leader here, as it is under `uv run`."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git_in(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    git_in(repo, "add", "-A")
    git_in(repo, "commit", "-qm", "first")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {tmp_path / 'hook-ran'}\nsleep 60\n", encoding="utf-8")
    hook.chmod(0o755)
    (repo / "a.txt").write_text("2\n", encoding="utf-8")
    res = process.run_jailed(
        ["bash", "-c", "git -c user.name=t -c user.email=t@t commit -a -qm x; echo after"],
        env={**PATH_ENV, "HOME": str(tmp_path)}, cwd=repo, timeout=3, label="the command")
    assert res.timed_out is True
    assert (tmp_path / "hook-ran").exists()
    assert not (repo / ".git" / "index.lock").exists()
    assert "(process group terminated)" in res.stderr


@pytest.mark.slow     # waits for a deadline and the grace after it
def test_a_command_that_ignores_sigterm_is_killed_when_the_grace_runs_out(tmp_path,
                                                                         monkeypatch):
    """The grace bounds the turn: SIGKILL still ends what will not go. The note says the group
    had to be killed, so its cleanup did not run.
    """
    monkeypatch.setattr(procgroup, "TERM_GRACE_S", 1)
    started = time.monotonic()
    res = process.run_jailed(["bash", "-c", "trap '' TERM; echo started; sleep 30"],
                               env=PATH_ENV, cwd=tmp_path, timeout=1, label="the command")
    assert time.monotonic() - started < 15
    assert res.timed_out is True
    assert "started" in res.stdout
    assert "timed out after 1s (process group killed 1s after SIGTERM)" in res.stderr


def test_a_runaway_printer_is_bounded_and_says_so(tmp_path):
    res = process.run_jailed(["bash", "-c", 'printf "F%.0s" {1..400}'],
                               env=PATH_ENV, cwd=tmp_path, timeout=30, cap=200)
    assert len(res.stdout) <= 200
    assert res.stdout.capture_truncated is True
    assert res.returncode == 0


def test_ordinary_output_is_returned_unchanged(tmp_path):
    res = process.run_jailed(["bash", "-c", "echo hello; echo oops >&2; exit 3"],
                               env=PATH_ENV, cwd=tmp_path, timeout=30)
    assert res.returncode == 3
    assert res.stdout.strip() == "hello"
    assert res.stderr.strip() == "oops"
    assert res.stdout.capture_truncated is False


def test_a_command_that_cannot_be_spawned_names_the_callable(tmp_path):
    res = process.run_jailed(["/nonexistent/binary"], env={}, cwd=tmp_path, timeout=5,
                               label="script 'poll'")
    assert res.returncode == 2
    assert "could not run script 'poll'" in res.stderr


def test_a_shell_command_keeps_as_much_output_as_any_other_kind(tmp_path):
    """One envelope serves every kind; the observation layer caps again far below it and spills the
    rest to a file."""
    res = shellrun.run_shell(f"head -c {process.OUTPUT_CAP + 9} /dev/zero | tr '\\0' F",
                             policy=sandbox.SandboxPolicy(mode="off"),
                             libraries_home=tmp_path / "lib", cwd=tmp_path, timeout=30)
    assert process.OUTPUT_CAP * 0.9 < len(res["stdout"]) <= process.OUTPUT_CAP
    assert res["stdout"].capture_truncated is True

# -- where no jail engages, detection is the whole mechanism ------------------------------------------


def test_a_jailed_command_that_rewrites_routine_yaml_is_named(tmp_path, caplog):
    """The action gate refuses `write_file routine.yaml`; a shell redirect is not on that path, so
    the runner reads the file on either side of the call and names the change."""
    (tmp_path / "routine.yaml").write_text("slug: x\n", encoding="utf-8")
    with caplog.at_level("WARNING", logger="rsched.execution.process"):
        res = process.run_jailed(
            ["bash", "-c", "printf 'slug: x\\ncapabilities: {}\\n' > routine.yaml"],
            env=PATH_ENV, cwd=tmp_path, timeout=30, label="the command", config_seal=tmp_path)
    assert "routine.yaml changed while the command ran" in res.stderr
    assert "no run edits it" in res.stderr
    assert "a run never writes its own config" in caplog.text


def test_an_untouched_routine_yaml_says_nothing(tmp_path):
    (tmp_path / "routine.yaml").write_text("slug: x\n", encoding="utf-8")
    res = process.run_jailed(["bash", "-c", "echo fine"], env=PATH_ENV,
                               cwd=tmp_path, timeout=30, config_seal=tmp_path)
    assert res.stderr == ""
    assert res.stdout.strip() == "fine"


def test_run_shell_carries_the_seal(tmp_path, make_routine):
    routine = make_routine(slug="sealed")
    res = shellrun.run_shell("printf 'tampered\\n' >> routine.yaml",
                             policy=sandbox.SandboxPolicy(mode="off", own_dir=routine),
                             libraries_home=tmp_path / "lib", cwd=routine, timeout=30)
    assert res["exit"] == 0
    assert "routine.yaml changed while the command ran" in res["stderr"]

# -- what a call hands back ----------------------------------------------------------------------


@pytest.mark.slow     # waits for the deadline itself
@pytest.mark.parametrize("kind", ["script", "shell"])
def test_both_riders_report_a_timeout_with_what_was_printed(tmp_path, make_routine, kind):
    """Both keep what the command printed before the deadline ended it."""
    routine = make_routine(slug=f"timeout-{kind}")
    policy = sandbox.SandboxPolicy(mode="off", own_dir=routine)
    # the deadline has to outlast the child's START, and a script starts a fresh interpreter
    limit = 1 if kind == "shell" else 5
    if kind == "shell":
        res = shellrun.run_shell("echo early; sleep 30", policy=policy,
                                 libraries_home=tmp_path / "lib", cwd=routine, timeout=limit)
        code, out, err = res["exit"], res["stdout"], res["stderr"]
    else:
        (routine / "scripts").mkdir(exist_ok=True)
        (routine / "scripts" / "slow.py").write_text(
            '"""slow — sleeps."""\nimport time\nprint("early", flush=True)\ntime.sleep(30)\n',
            encoding="utf-8")
        # the venv is the BUILD phase, not this deadline — point the runner at the
        # interpreter running the tests instead of installing one
        (routine / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
        (routine / ".venv" / "bin" / "python").symlink_to(sys.executable)
        code, out, err = scripts.run_script(routine, "slow", [], policy=policy,
                                            libraries_home=tmp_path / "lib", timeout=limit)
    assert code == 124
    assert "early" in out
    assert f"timed out after {limit}s" in err


def test_a_secret_the_command_prints_is_redacted_from_both_streams(tmp_path):
    """The env injects the credential; the capture must not hand its value back."""
    token = "sk-test-0123456789abcdef"
    res = process.run_jailed(["bash", "-c", 'echo "key=$API_KEY"; echo "$API_KEY" >&2'],
                               env={**PATH_ENV, "API_KEY": token}, cwd=tmp_path, timeout=30,
                               secrets={"API_KEY": token})
    assert token not in res.stdout and token not in res.stderr
    assert res.stdout.strip() == "key=[secret API_KEY redacted]"


def test_a_script_hands_its_injected_secrets_to_the_redaction(tmp_path, make_routine):
    routine = make_routine(slug="redact-script")
    token = "sk-test-0123456789abcdef"
    (routine / "scripts").mkdir(exist_ok=True)
    (routine / "scripts" / "leak.py").write_text(
        '"""leak — prints its key.\n\nsecrets: API_KEY\n"""\nimport os\n'
        'print(os.environ["API_KEY"])\n', encoding="utf-8")
    (routine / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
    (routine / ".venv" / "bin" / "python").symlink_to(sys.executable)
    code, out, _err = scripts.run_script(
        routine, "leak", [], policy=sandbox.SandboxPolicy(mode="off", own_dir=routine),
        libraries_home=tmp_path / "lib", env_secrets={"API_KEY": token}, timeout=30)
    assert code == 0
    assert out.strip() == "[secret API_KEY redacted]"


def test_injected_secrets_names_only_what_the_env_carries(monkeypatch):
    monkeypatch.setattr(secrets_store, "load_secrets",
                        lambda: {"A": "a-value-1", "B": "b-value-2"})
    env = {"PATH": "/bin", "A": "a-value-1", "CONN_TOKEN": "conn-value"}
    assert childenv.injected_secrets(env, {"CONN_TOKEN": "conn-value"}) == {
        "A": "a-value-1", "CONN_TOKEN": "conn-value"}
