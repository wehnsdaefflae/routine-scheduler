"""The shell-write scan leaves out the run's scratch folder beside its own record."""

from rsched.engine.actions import shellwrite
from rsched.sandbox.sandbox import SandboxPolicy


def test_a_temporary_file_is_no_write_the_scan_reports(tmp_path):
    """The scan names what a command wrote past the file gate. Its temporary files are where it
    was sent with them, and thousands of them would use up the scan's bound for the whole
    routine."""
    run_dir, made = tmp_path / "runs" / "r1", tmp_path / "tmp-of-the-run"
    for folder in (run_dir, made, tmp_path / "state"):
        folder.mkdir(parents=True)
    policy = SandboxPolicy(own_dir=tmp_path)
    before = shellwrite.scan(policy, skip=(run_dir, made))
    (made / "part-001.tmp").write_text("t")
    (run_dir / "status.json").write_text("{}")
    assert shellwrite.scan(policy, skip=(run_dir, made)).trees == before.trees
    (tmp_path / "state" / "result.txt").write_text("r")
    seen = shellwrite.scan(policy, skip=(run_dir, made)).trees[tmp_path]
    assert str(tmp_path / "state" / "result.txt") in seen
    # and without the skip the temporary file is one more write
    assert str(made / "part-001.tmp") in shellwrite.scan(policy, skip=(run_dir,)).trees[tmp_path]


def test_a_shell_command_writing_its_temporary_file_is_not_an_ungated_write(make_routine,
                                                                            tmp_path):
    """The mark says a command wrote past the file gate, and opens an audit. A temporary file in
    the folder the run was given for them is not that, even for a routine granted the whole home
    the folder lies in, while a write beside it still is."""
    from helpers import run_context, server_config
    from rsched.core import scratch
    from rsched.engine.actions.executor import dispatch
    from rsched.permissions.grantpolicy import GrantPolicy

    server = server_config(libraries_home=tmp_path / "libraries", sandbox="off")
    (server.libraries_home / "utils").mkdir(parents=True)
    ctx = run_context(make_routine(slug="sheller"), "20260903-120000", server=server,
                      grants=GrantPolicy(actions=frozenset({"shell"})))
    ctx.routine.fs_write_roots = [ctx.routine.dir.parent]
    with scratch.entered(ctx.routine.dir, ctx.run_ts) as made:
        quiet = dispatch({"kind": "shell", "command": 'echo t > "$TMPDIR/part.tmp"'}, ctx)
        loud = dispatch({"kind": "shell", "command": "echo r > state/result.txt"}, ctx)
    assert (made / "part.tmp").read_text() == "t\n" and quiet["exit"] == 0
    assert "ungated_write" not in quiet and loud.get("ungated_write") is True
