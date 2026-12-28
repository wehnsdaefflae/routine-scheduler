"""The `shell` action: who is offered it, what a command's ending reads as, the jail it runs in, and
the mark a command that WROTE leaves on its observation and in the health stream."""

import threading
import time
from pathlib import Path

import jsonschema
import pytest

from helpers import health_events, run_context, server_config
from rsched.engine.actions import shellwrite
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.executor import dispatch
from rsched.engine.actions.kindsurface import effective_kinds, schema_for_kinds
from rsched.engine.actions.validate import validate_action
from rsched.engine.observations.render import format_observation
from rsched.execution import process
from rsched.permissions.capabilities import GATED_KINDS
from rsched.permissions.grantpolicy import GrantPolicy


@pytest.fixture
def shell_ctx(make_routine, tmp_path):
    # the jail's INPUTS are pinned separately; this exercises exec
    server = server_config(libraries_home=tmp_path / "libraries", sandbox="off")
    (server.libraries_home / "utils").mkdir(parents=True)
    return run_context(make_routine(slug="sheller"), "20260903-120000", server=server,
                       grants=GrantPolicy(actions=frozenset({"shell"})))


# ---- the contract ------------------------------------------------------------------------------


def test_shell_is_a_gated_kind_with_the_shell_permission_as_its_source():
    from rsched.permissions.capabilities import DEFAULT_KIND_SOURCE
    assert "shell" in GATED_KINDS
    assert DEFAULT_KIND_SOURCE["shell"] == "shell"


def test_schema_accepts_the_command_and_its_two_options():
    v = jsonschema.Draft202012Validator(ACTION_SCHEMA)
    action = {"say": "s", "kind": "shell", "command": "ls -la | head",
              "timeout_s": 900, "path": "state"}
    v.validate(action)
    assert validate_action(action) == []
    assert validate_action({"say": "s", "kind": "shell"}) == [
        "kind=shell requires a non-empty 'command' field"]


def test_the_kind_is_ungeneratable_without_the_capability():
    """A routine without the capability is not sent the kind at all, so a denied call is never
    generated."""
    without = GrantPolicy()
    assert "shell" not in effective_kinds(None, without)
    projected = schema_for_kinds(effective_kinds(None, without))
    assert "shell" not in projected["properties"]["kind"]["enum"]
    assert "command" not in projected["properties"]
    # and the validator refuses it too, with a denial naming the covering permission
    denial = without.deny({"kind": "shell", "command": "rm -rf /"})
    assert "kind=shell is switched OFF" in denial
    assert "shell permission" in denial


def test_the_capability_switches_it_on_end_to_end():
    with_shell = GrantPolicy(actions=frozenset({"shell"}))
    assert "shell" in effective_kinds(None, with_shell)
    assert with_shell.deny({"kind": "shell", "command": "true"}) is None
    assert validate_action({"say": "s", "kind": "shell", "command": "true"},
                           allowed_kinds={"shell"}, grants=with_shell) == []


def test_the_permission_doc_requires_the_action_not_the_util():
    """The seeded document is what a new instance gets; it requires the action."""
    from rsched.core.frontmatter import parse_lenient
    from rsched.permissions.capabilities import normalize_capabilities

    doc = (Path(__file__).resolve().parents[3] / "library-seed" / "permissions" / "shell.md")
    meta, body = parse_lenient(doc.read_text(encoding="utf-8"))
    req, problems = normalize_capabilities(meta.get("requires"), label="requires", requires=True)
    assert problems == []
    assert req == {"actions": ["shell"]}
    assert "util" not in body.split("ACTION")[0]     # the prose leads with the action, not a util


# ---- the effect --------------------------------------------------------------------------------


def test_command_runs_and_captures_both_streams(shell_ctx):
    obs = dispatch({"kind": "shell", "command": "printf 'a\\nb\\n' | wc -l; echo oops >&2"},
                   shell_ctx)
    assert obs["exit"] == 0
    assert (obs["stdout"].strip(), "oops" in obs["stderr"]) == ("2", True)
    assert format_observation(obs).startswith(   # whose 0 it is: engine/observations/exit_attribution.py
        "OBSERVATION (shell, exit 0 — the exit of `echo`, the last command, not of `wc`):")


def test_a_failing_command_reports_its_exit_and_adds_no_advice(shell_ctx):
    """`grep -q`, `test -f` and a suite the run is iterating on all exit non-zero as their
    ANSWER, so a "you should have written a util" tail on every failure would be noise on the
    normal path. The promotion conduct lives in the kind's bullet and the permission body."""
    obs = dispatch({"kind": "shell", "command": "exit 3"}, shell_ctx)
    assert obs["exit"] == 3
    assert "hint" not in obs
    assert format_observation(obs).startswith("OBSERVATION (shell, exit 3):")


def test_a_signalled_child_reaches_the_health_stream(shell_ctx, tmp_path):
    """A child the kernel stops leaves the engine alive and the run reading an ordinary failed
    command, so the health stream is where the kill shows."""
    shell_ctx.server.routines_home = tmp_path / "rhome"
    obs = dispatch({"kind": "shell", "command": "kill -9 $$"}, shell_ctx)
    assert obs["exit"] < 0                                   # a signal, not an exit status
    events = health_events(tmp_path / "rhome")
    assert [e["event"] for e in events] == ["util_killed"]
    assert events[0]["kind"] == "shell" and events[0]["signal"] == 9
    assert events[0]["routine"] == "sheller"


def test_a_signalled_child_tells_the_author_too_not_only_the_operator(shell_ctx, tmp_path):
    """The same kill reaches the run that made the call, in words with a next move."""
    shell_ctx.server.routines_home = tmp_path / "rhome"
    obs = dispatch({"kind": "shell", "command": "kill -9 $$"}, shell_ctx)
    assert obs["exit"] < 0
    assert obs["killed_by"] == "SIGKILL", obs          # the NAME, not just the number
    assert obs["signal"] == 9
    assert obs["kill_cause"] in ("oom_kill", "signal_kill")
    text = format_observation(obs)
    assert "[killed]" in text, text
    assert "SIGKILL" in text, text


def test_an_oom_kill_names_the_cause_the_peak_and_the_way_out(shell_ctx, tmp_path, monkeypatch):
    """The verdict comes from the daemon's own `classify_cause`, not a second classifier, and
    the peak rides the observation only where it SUPPORTS that verdict — on a plain
    signal_kill the run-wide high-water mark says nothing about this death, and a number
    there would send the author diagnosing memory for a deploy or a manual stop.
    """
    import rsched.runs.deathcause as reap

    monkeypatch.setattr(reap, "_host_ram_kb", lambda: 8 * 1024 * 1024)   # 8 GB host
    monkeypatch.setattr("resource.getrusage",
                        lambda _who: type("R", (), {"ru_maxrss": 5_103_384})())
    shell_ctx.server.routines_home = tmp_path / "rhome"
    obs = dispatch({"kind": "shell", "command": "kill -9 $$"}, shell_ctx)
    assert obs["kill_cause"] == "oom_kill", obs
    assert obs["children_vm_hwm_kb"] == 5_103_384
    text = format_observation(obs)
    assert "OUT-OF-MEMORY" in text, text
    assert "4.9 GB" in text, text                       # the peak, in a unit a person reads
    assert "killed again" in text, text                 # and why re-running is the wrong move


def test_a_peak_far_below_the_ceiling_is_not_called_an_oom(shell_ctx, tmp_path, monkeypatch):
    """A 60 MB peak under an 8 GB ceiling is no evidence of an out-of-memory kill, and a confident
    wrong diagnosis is worse than none."""
    import rsched.runs.deathcause as reap

    monkeypatch.setattr(reap, "_host_ram_kb", lambda: 8 * 1024 * 1024)
    monkeypatch.setattr("resource.getrusage",
                        lambda _who: type("R", (), {"ru_maxrss": 60_000})())
    shell_ctx.server.routines_home = tmp_path / "rhome"
    obs = dispatch({"kind": "shell", "command": "kill -9 $$"}, shell_ctx)
    assert obs["kill_cause"] == "signal_kill", obs
    assert "children_vm_hwm_kb" not in obs
    text = format_observation(obs)
    assert "OUT-OF-MEMORY" not in text, text
    assert "something outside it ended it" in text, text


def test_an_ordinary_exit_carries_no_kill_fields(shell_ctx):
    """The negative case: nothing is added to the overwhelming majority of observations."""
    obs = dispatch({"kind": "shell", "command": "exit 1"}, shell_ctx)
    assert "killed_by" not in obs and "kill_cause" not in obs
    assert "[killed]" not in format_observation(obs)


def test_timeout_ends_the_process_group_and_reports_124(shell_ctx):
    obs = dispatch({"kind": "shell", "command": "sleep 30", "timeout_s": 1}, shell_ctx)
    assert obs["exit"] == process.TIMEOUT_EXIT == 124
    assert obs["timed_out"] is True
    assert "timed out after 1s (process group terminated)" in obs["stderr"]


def test_cwd_defaults_to_the_routine_dir_and_path_moves_it(shell_ctx):
    (shell_ctx.routine.dir / "state" / "marker.txt").write_text("x", encoding="utf-8")
    here = dispatch({"kind": "shell", "command": "pwd"}, shell_ctx)
    assert here["stdout"].strip() == str(shell_ctx.routine.dir)
    assert "cwd" not in here                       # the default is not worth an observation line
    there = dispatch({"kind": "shell", "command": "ls", "path": "state"}, shell_ctx)
    assert "marker.txt" in there["stdout"]
    assert there["cwd"] == str(shell_ctx.routine.dir / "state")
    assert "in " + there["cwd"] in format_observation(there)


def test_no_store_secret_reaches_the_command(shell_ctx, monkeypatch):
    """A shell command declares no secrets, so none is injected and the daemon's own copy is
    scrubbed."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {"SHELL_TEST_TOKEN": "s3cret"})
    monkeypatch.setenv("SHELL_TEST_TOKEN", "s3cret")
    obs = dispatch({"kind": "shell", "command": 'echo "[${SHELL_TEST_TOKEN:-absent}]"'},
                   shell_ctx)
    assert obs["stdout"].strip() == "[absent]"


def test_output_is_capped_per_stream_and_spilled_in_full(shell_ctx):
    """ONE capture envelope for all three callable kinds (`process.OUTPUT_CAP`, read through
    `captured_output.read_capped`), and the band between that and the (much smaller)
    observation cap is saved to `.util_outputs/` like a util's."""
    from rsched.engine.observations.truncation import OBS_CAP_CHARS
    from rsched.execution.process import OUTPUT_CAP

    shell_ctx.turn = 7
    obs = dispatch({"kind": "shell",
                    "command": "python3 -c \"print('F' * 200_000)\""}, shell_ctx)
    assert obs["truncated"] is True
    assert len(obs["stdout"]) <= OBS_CAP_CHARS + 200         # the observation stays small
    rel = obs["full_output"]["stdout"]
    assert "t7-shell.out" in rel
    saved = (shell_ctx.routine.dir / rel).read_text(encoding="utf-8")
    assert len(saved) <= OUTPUT_CAP                          # …and the spill carries the cap
    assert "[full output]" in format_observation(obs)


def test_an_empty_command_is_refused_before_a_process_exists(shell_ctx):
    obs = dispatch({"kind": "shell", "command": "   "}, shell_ctx)
    assert obs["exit"] == 2
    assert obs["stderr"] == "empty command"


# -- the sandbox (the thing that must NOT have changed) ----------------------------------


def test_the_jail_is_the_runs_own_roots_and_outbound_net(shell_ctx, monkeypatch):
    """The run's granted roots and outbound net, no narrower and no wider."""
    seen = {}

    def fake_wrap(cmd, *, policy, libraries_home, net, fs_roots, fs_paths):
        seen.update(policy=policy, net=net, fs_roots=fs_roots, fs_paths=fs_paths, cmd=cmd)
        return list(cmd)

    monkeypatch.setattr("rsched.sandbox.sandbox.wrap", fake_wrap)
    shell_ctx.server.sandbox = "permissive"
    dispatch({"kind": "shell", "command": "true"}, shell_ctx)
    assert seen["net"] is True and seen["fs_roots"] is True and seen["fs_paths"] == ()
    assert seen["cmd"][:2] == ["bash", "-c"]
    # the policy is the RUN's, exactly as `util` builds it — not a fresh, wider one
    assert seen["policy"].own_dir == shell_ctx.routine.dir
    assert seen["policy"].mode == "permissive"


def test_a_strict_mode_refusal_becomes_an_observation_not_a_crash(shell_ctx, monkeypatch):
    from rsched.sandbox import sandbox

    def refuse(*_a, **_k):
        raise sandbox.SandboxRefusal("the jail cannot engage")

    monkeypatch.setattr("rsched.sandbox.sandbox.wrap", refuse)
    obs = dispatch({"kind": "shell", "command": "true"}, shell_ctx)
    assert obs["exit"] == 2
    assert "the jail cannot engage" in obs["stderr"]


def test_the_deadline_is_not_a_signal_and_raises_no_kernel_kill_event(shell_ctx, tmp_path):
    """The complement of the test above, and the reason `TIMEOUT_EXIT` is positive."""
    shell_ctx.server.routines_home = tmp_path / "rhome"
    obs = dispatch({"kind": "shell", "command": "sleep 30", "timeout_s": 1}, shell_ctx)
    assert obs["exit"] == process.TIMEOUT_EXIT  # positive, so it is not read as a signal
    assert not health_events(tmp_path / "rhome", event="util_killed")   # no KERNEL-KILL event


def test_the_runs_abort_is_not_a_signal_either(shell_ctx, tmp_path):
    """The abort ends the group on SIGTERM, which would read as a kernel kill, so it exits
    `ABORT_EXIT` and says why."""
    shell_ctx.server.routines_home = tmp_path / "rhome"
    shell_ctx.aborted = (shell_ctx.routine.dir / "started").exists
    obs = dispatch({"kind": "shell", "command": "touch started; sleep 30", "timeout_s": 60},
                   shell_ctx)
    assert obs["exit"] == process.ABORT_EXIT == 130
    assert obs["aborted"] is True
    assert "timed_out" not in obs
    assert "the command was ended by the run's abort after" in obs["stderr"]
    assert not health_events(tmp_path / "rhome", event="util_killed")   # no KERNEL-KILL event


# ---- a command that wrote says so: the shell passes no file-action gate ----------------------


def test_a_write_shaped_command_is_marked_as_an_ungated_write(shell_ctx):
    obs = dispatch({"kind": "shell", "command": "echo hi > state/via-shell.txt"}, shell_ctx)
    assert obs["exit"] == 0
    assert obs["ungated_write"] is True, (
        "a shell redirect bypasses every file-action protection; the observation must say so")


def test_the_marker_fires_on_the_paths_the_file_gate_would_have_refused(shell_ctx):
    """The cases that matter most: the things `write_gate` exists to refuse, each one actually
    carried out — the marker answers what a command WROTE, so a command that tried and failed
    is a command that wrote nothing.
    """
    routine_dir = shell_ctx.routine.dir
    (routine_dir / ".memory").mkdir(exist_ok=True)
    (routine_dir / ".memory" / "INDEX.md").write_text("i\n")
    (routine_dir / "runs" / "20260101-000000").mkdir(parents=True, exist_ok=True)
    (routine_dir / "stages").mkdir(exist_ok=True)
    (routine_dir / "stages" / "orient.md").write_text("a\n")
    (routine_dir / "state" / "old").mkdir(parents=True, exist_ok=True)
    for command in ("echo x >> .memory/INDEX.md",
                    "echo y > runs/20260101-000000/transcript.jsonl",
                    "printf z > routine.yaml",
                    "tee main.md < /dev/null",
                    "sed -i s/a/b/ stages/orient.md",
                    "rm -rf state/old"):
        obs = dispatch({"kind": "shell", "command": command}, shell_ctx)
        assert obs.get("ungated_write") is True, f"not marked: {command!r}"


def test_a_gated_write_that_failed_is_not_marked(shell_ctx):
    """The signal's whole value is that a row means a write happened. A redirect into a
    directory that does not exist writes nothing, and the old shape classifier filed a row for
    it anyway — one of the ways its rate of false rows climbed with every narrowing.
    """
    obs = dispatch({"kind": "shell", "command": "cat x >> no/such/dir/out.txt"}, shell_ctx)
    assert obs["exit"] != 0
    assert "ungated_write" not in obs


def test_a_read_only_command_is_not_marked(shell_ctx):
    """The marker has to be worth reading, so it must not fire on every command."""
    for command in ("ls state", "cat state/x 2>/dev/null; true", "grep -c . main.md || true",
                    "git status --short", "wc -l main.md", "echo 'x > y'", 'grep "a > b" m'):
        obs = dispatch({"kind": "shell", "command": command}, shell_ctx)
        assert "ungated_write" not in obs, f"falsely marked: {command!r}"


def test_a_command_that_only_reads_is_not_marked_however_write_shaped_it_looks(shell_ctx):
    """F1098: the rows that made the signal untrustworthy. Every command here was flagged by
    the shape classifier and wrote nothing — five of seven rows on the audit night of
    2026-12-24. Reading what a command DID write is what tells them from a real write, and no
    shape list can.
    """
    dispatch({"kind": "shell", "command": "echo seed > state/seed.txt"}, shell_ctx)
    for command in (
            # a `>` inside an inline program that only reads
            """python3 -c "print(open('state/seed.txt').read() > '')" """,
            # a grep whose PATTERN is write-shaped
            "grep -r 'tee ' state || true",
            # a redirect to jail scratch, which no grant covers
            "echo repro > /tmp/f1098-repro.json",
            # an sqlite read whose output goes to scratch
            "cat state/seed.txt > /tmp/f1098-copy.txt",
            # a git verb the shape list calls a write, reading only
            "git stash list",
    ):
        obs = dispatch({"kind": "shell", "command": command}, shell_ctx)
        assert "ungated_write" not in obs, f"falsely marked: {command!r}"


def test_the_runs_own_record_is_not_read_as_the_commands_write(shell_ctx):
    """The engine writes `transcript.jsonl` and `status.json` on every turn, and a `shell` call
    may be BACKGROUNDED — so those writes land between the two scans. Were the run's own
    directory walked, every backgrounded command would file a row for the engine's bookkeeping.
    Nothing is gated there either: the file actions refuse nothing inside it.
    """
    run_dir = shell_ctx.run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    obs = dispatch({"kind": "shell",
                    "command": f"echo turn >> {run_dir}/transcript.jsonl"}, shell_ctx)
    assert obs["exit"] == 0
    assert "ungated_write" not in obs


def test_a_write_no_shape_list_would_have_caught_is_marked(shell_ctx):
    """The other direction, which is why narrowing shapes could never converge: a write the
    classifier's list does not name is still a write, and the scan sees it.
    """
    obs = dispatch(
        {"kind": "shell",
         "command": "python3 -c \"import pathlib; pathlib.Path('state/q.txt').write_bytes(b'x')\""},
        shell_ctx)
    assert obs.get("ungated_write") is True


@pytest.fixture
def slow_root(shell_ctx, tmp_path, monkeypatch):
    """A granted write root whose listing does not answer until the test is over, as on a network
    mount that is slow or gone; the paths listed are in `slow_root.asked`."""
    root = tmp_path / "nas"
    root.mkdir()
    (root / "file.txt").write_text("x")
    shell_ctx.routine.fs_write_roots = [root]
    answered = threading.Event()
    real = shellwrite.os.scandir

    def scandir(path):
        if Path(path) == root:
            scandir.asked.append(path)
            answered.wait(20)
        return real(path)

    scandir.asked = []
    monkeypatch.setattr(shellwrite.os, "scandir", scandir)
    monkeypatch.setattr(shellwrite, "SCAN_S", 0.3)
    monkeypatch.setattr(shellwrite, "_GIVEN_UP", set())
    yield scandir
    answered.set()


def test_a_folder_that_does_not_answer_holds_no_command(shell_ctx, slow_root):
    """The limit on a command is the author's; the engine's own look at the folders comes on top,
    so it must end by itself, and a folder that did not answer once is not asked again."""
    began = time.monotonic()
    first = dispatch({"kind": "shell", "command": "cat main.md; true"}, shell_ctx)
    dispatch({"kind": "shell", "command": "cat main.md; true"}, shell_ctx)
    assert time.monotonic() - began < 10
    assert len(slow_root.asked) == 1
    assert first["ungated_write"] is True          # it cannot be said that nothing was written
    detail = _rows(shell_ctx)[0]["detail"]
    assert "unknown" in detail and "/nas" in detail


def test_a_slow_folder_does_not_hide_a_write_elsewhere(shell_ctx, slow_root):
    dispatch({"kind": "shell", "command": "echo hi > state/seen.txt"}, shell_ctx)
    detail = _rows(shell_ctx)[0]["detail"]
    assert "state/seen.txt" in detail and "/nas" in detail
    assert slow_root.asked


def test_a_walk_cut_short_names_no_path_as_written(shell_ctx, tmp_path, monkeypatch):
    """Two part-walks stop at different places, and what only one of them reached was not written."""
    root = tmp_path / "large"
    root.mkdir()
    for n in range(20):
        (root / f"f{n}").write_text("x")
    shell_ctx.routine.fs_write_roots = [root]
    monkeypatch.setattr(shellwrite, "_GIVEN_UP", set())
    monkeypatch.setattr(shellwrite, "ENTRY_CAP", 15)
    dispatch({"kind": "shell", "command": f"rm {root}/f1; true"}, shell_ctx)
    assert "unknown" in _rows(shell_ctx)[0]["detail"]


def _rows(ctx) -> list[dict]:
    return health_events(ctx.server.routines_home, event="ungated_write")


def test_an_ungated_write_reaches_the_health_stream(shell_ctx):
    obs = dispatch({"kind": "shell", "command": "echo hi > state/audited.txt"}, shell_ctx)
    assert obs["ungated_write"] is True
    rows = _rows(shell_ctx)
    assert len(rows) == 1, rows
    assert rows[0]["routine"] == "sheller"
    assert rows[0]["run_id"] == shell_ctx.run_id   # the row's job is to name the run to open
    assert "state/audited.txt" in rows[0]["detail"], (
        "the row names what was WRITTEN, so an auditor can judge it without rerunning anything")
    assert "wrote" in rows[0]["detail"]


def test_a_runs_many_writes_file_one_row(shell_ctx):
    """One row per run, not per command: every observation already carries the mark."""
    for i in range(4):
        dispatch({"kind": "shell", "command": f"echo {i} > state/w{i}.txt"}, shell_ctx)
    assert len(_rows(shell_ctx)) == 1


def test_a_read_only_run_files_nothing(shell_ctx):
    """The event has to be worth reading, so a run that wrote nothing must not appear."""
    for command in ("ls state", "wc -l main.md", "cat state/x 2>/dev/null; true"):
        dispatch({"kind": "shell", "command": command}, shell_ctx)
    assert _rows(shell_ctx) == []


def test_the_event_is_not_counted_as_blocked_work():
    """Nothing was prevented, the writes happened, so the fleet does not read as stuck on it."""
    from rsched.health.vocab import BLOCKED_EVENTS

    assert "ungated_write" not in BLOCKED_EVENTS
