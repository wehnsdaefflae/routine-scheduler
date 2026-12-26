"""The seals a file action meets on the path it resolves to: they hold for a context with no grant
policy, and the job store's follows the routine's own `jobs` dial."""

from __future__ import annotations

from helpers import action_ctx, run_context, server_config
from rsched.engine.files import seals
from rsched.engine.files.fsops import do_delete, do_mkdir, do_move
from rsched.engine.files.read import do_read_file
from rsched.engine.files.write import do_edit_file, do_write_file
from rsched.engine.loop.run_context import RunContext
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.sandbox import sealtable

TRAVERSAL = "state/../.memory/INDEX.md"
OWN_RECORD = '{"jobs": {"train-7b": {"state": "running"}}}'


def _memory_ctx(make_routine, tmp_path) -> RunContext:
    d = make_routine()
    (d / ".memory").mkdir()
    (d / ".memory" / "INDEX.md").write_text("# INDEX\n- topic — engine-written\n",
                                            encoding="utf-8")
    return action_ctx(d, tmp_path, ts="20260922-070000")


def test_a_traversal_write_into_memory_is_refused(make_routine, tmp_path):
    ctx = _memory_ctx(make_routine, tmp_path)
    obs = do_write_file({"kind": "write_file", "path": TRAVERSAL, "content": "mine now"}, ctx)
    assert "memory_read / memory_write" in obs["error"]
    assert (ctx.routine.dir / ".memory" / "INDEX.md").read_text().startswith("# INDEX")


def test_an_absolute_write_into_memory_is_refused(make_routine, tmp_path):
    ctx = _memory_ctx(make_routine, tmp_path)
    absolute = str(ctx.routine.dir / ".memory" / "INDEX.md")
    obs = do_write_file({"kind": "write_file", "path": absolute, "content": "mine now"}, ctx)
    assert "memory_read / memory_write" in obs["error"]


def test_every_write_shaped_action_holds_the_seal(make_routine, tmp_path):
    ctx = _memory_ctx(make_routine, tmp_path)
    assert "memory_read" in do_edit_file(
        {"kind": "edit_file", "path": TRAVERSAL, "anchor": "INDEX",
         "replacement": "x"}, ctx)["error"]
    assert "memory_read" in do_delete({"kind": "delete", "path": TRAVERSAL}, ctx)["error"]
    assert "memory_read" in do_mkdir(
        {"kind": "mkdir", "path": "state/../.memory/new"}, ctx)["error"]
    moved = do_move({"kind": "move", "src": "state", "dst": "state/../.memory/stolen"}, ctx)
    assert "memory_read" in moved["error"]
    assert (ctx.routine.dir / ".memory" / "INDEX.md").is_file()


def test_the_seal_covers_reads_too(make_routine, tmp_path):
    """`memory_read` is gated by the `memory` capability and caps what it returns; a
    `read_file` around it is the same bypass in the other direction."""
    ctx = _memory_ctx(make_routine, tmp_path)
    obs = do_read_file({"kind": "read_file", "path": TRAVERSAL}, ctx)
    assert "memory_read / memory_write" in obs["error"]


def test_ordinary_paths_are_untouched(make_routine, tmp_path):
    ctx = _memory_ctx(make_routine, tmp_path)
    obs = do_write_file({"kind": "write_file", "path": "state/notes.md", "content": "hi"}, ctx)
    assert "error" not in obs
    # a sibling directory whose NAME starts the same way is not the memory dir
    ok = do_write_file({"kind": "write_file", "path": ".memory-notes/x.md", "content": "hi"},
                       ctx)
    assert "error" not in ok


def _unrestricted(routine_dir, tmp_path) -> RunContext:
    """A context with no policy at all: the state `RunContext.grants` calls unrestricted."""
    return run_context(routine_dir, "20261016-070000", grants=None,
                       server=server_config(libraries_home=tmp_path / "libraries"))


def test_the_engines_own_runs_record_is_refused_without_a_policy(make_routine, tmp_path):
    d = make_routine()
    ctx = _unrestricted(d, tmp_path)
    target = d / "runs" / "20260101-000000" / "status.json"
    target.parent.mkdir(parents=True)
    target.write_text('{"outcome": "ok"}', encoding="utf-8")

    obs = do_write_file({"kind": "write_file", "path": str(target),
                         "content": '{"outcome": "failed"}'}, ctx)

    assert "engine-owned" in obs["error"]
    assert target.read_text(encoding="utf-8") == '{"outcome": "ok"}'


def test_routine_yaml_is_refused_without_a_policy(make_routine, tmp_path):
    d = make_routine()
    ctx = _unrestricted(d, tmp_path)
    before = (d / "routine.yaml").read_text(encoding="utf-8")

    obs = do_write_file({"kind": "write_file", "path": str(d / "routine.yaml"),
                         "content": "name: mine now\n"}, ctx)

    assert "routine.yaml is config" in obs["error"]
    assert (d / "routine.yaml").read_text(encoding="utf-8") == before


def test_an_ordinary_write_still_lands_without_a_policy(make_routine, tmp_path):
    """The seals are the only thing unrestricted means less of — not every write."""
    d = make_routine()
    ctx = _unrestricted(d, tmp_path)

    obs = do_write_file({"kind": "write_file", "path": "state/ordinary.txt",
                         "content": "kept"}, ctx)

    assert not obs.get("error"), obs
    assert (d / "state" / "ordinary.txt").read_text(encoding="utf-8") == "kept"


def test_the_memory_seal_holds_without_a_policy(make_routine, tmp_path):
    d = make_routine()
    (d / ".memory").mkdir()
    ctx = _unrestricted(d, tmp_path)

    obs = do_write_file({"kind": "write_file", "path": str(d / ".memory" / "INDEX.md"),
                         "content": "mine now"}, ctx)

    assert "memory_read / memory_write" in obs["error"]


def _dial_ctx(routine_dir, tmp_path, **fields):
    return run_context(routine_dir, "20261023-060000",
                       server=server_config(libraries_home=tmp_path / "libraries"), **fields)


def _write_own_jobs_json(routine_dir, ctx):
    return do_write_file({"kind": "write_file",
                          "path": str(routine_dir / "state" / "jobs.json"),
                          "content": OWN_RECORD}, ctx)


def test_a_routine_without_the_job_layer_writes_its_own_jobs_json(make_routine, tmp_path):
    """With the layer off, `state/jobs.json` is the routine's own file under a name it happens to
    share."""
    d = make_routine()
    ctx = _dial_ctx(d, tmp_path, grants=GrantPolicy(jobs="off"))

    obs = _write_own_jobs_json(d, ctx)

    assert not obs.get("error"), obs.get("error")
    assert (d / "state" / "jobs.json").read_text(encoding="utf-8") == OWN_RECORD


def test_a_routine_that_keeps_jobs_is_still_refused_its_job_store(make_routine, tmp_path):
    """A generic write could fake a checkpoint."""
    d = make_routine()
    ctx = _dial_ctx(d, tmp_path, grants=GrantPolicy(jobs="on"))

    obs = _write_own_jobs_json(d, ctx)

    assert "job store" in obs["error"]
    assert not (d / "state" / "jobs.json").exists()


def test_without_a_policy_the_job_store_stays_sealed(make_routine, tmp_path):
    """No policy is not knowledge that the dial is off."""
    d = make_routine()
    ctx = _dial_ctx(d, tmp_path, grants=None)

    assert "job store" in _write_own_jobs_json(d, ctx)["error"]


def test_a_policy_from_the_old_build_keeps_the_seal_rather_than_failing_open(make_routine,
                                                                            tmp_path):
    """A policy object held across a release cannot answer `jobs_on`, so the routine's own
    capabilities are read; the one thing it must not do is unseal."""
    d = make_routine()

    class _Held:                                   # a policy that has no `jobs_on` to ask
        tasks_on = True

    ctx = _dial_ctx(d, tmp_path, grants=_Held())
    ctx.routine.capabilities["jobs"] = "on"

    assert "job store" in _write_own_jobs_json(d, ctx)["error"]


def test_the_obligations_store_is_sealed_whatever_the_jobs_dial_says(make_routine, tmp_path):
    """No setting turns obligations off, so that half of the seal is unconditional."""
    d = make_routine()

    for dial in ("off", "on"):
        ctx = _dial_ctx(d, tmp_path, grants=GrantPolicy(jobs=dial))
        err = seals.write_gate(ctx, (d / "state" / "obligations.json").resolve())
        assert err == sealtable.OBLIGATIONS_REFUSAL, dial


def test_a_removal_of_the_tree_follows_the_dial_too(make_routine, tmp_path):
    """The removal gate asks the same question of everything a delete would take WITH it, and
    reads the same dial: a kept store cannot be removed by deleting its directory, while the
    routine that owns its own file may remove it."""
    for dial, expect_refusal in (("on", True), ("off", False)):
        d = make_routine(f"rm{dial}")
        (d / "state" / "jobs.json").write_text(OWN_RECORD, encoding="utf-8")
        ctx = _dial_ctx(d, tmp_path, grants=GrantPolicy(jobs=dial))

        err = seals.write_gate(ctx, (d / "state").resolve(), creates=False)

        assert bool(err and "job store" in err) is expect_refusal, (dial, err)
