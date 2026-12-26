"""The jail withholds from a command what the engine's write gate refuses: the own directory is listed
and its ordinary children stay writable, while the config, the recipe and the engine's own records are
not."""

from __future__ import annotations

from pathlib import Path

from ctx_builders import make_ctx
from helpers import run_context, server_config
from jail_builders import close_tmp, needs_landlock
from rsched.engine.actions.executor import dispatch
from rsched.permissions.capabilities import CONFIG_FILE, RECIPE_PREFIXES
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.sandbox import ownseal, sandbox


def _dir_with_children(tmp_path: Path) -> Path:
    own = tmp_path / "a-routine"
    for name in (".memory", "runs", ".util_outputs", ".doc_cache", ".ledger", "stages",
                 "state", "artifacts", "scripts"):
        (own / name).mkdir(parents=True)
    for name in ("routine.yaml", "main.md", "tuning.yaml", "LEDGER.md", "notes.md"):
        (own / name).write_text("x\n", encoding="utf-8")
    return own


def _spec(own: Path, *,
          recipe_unlocked: bool = False) -> tuple[set[str], set[str], set[str]]:
    """The own-dir mount's READ, WRITE and LIST-ONLY rules."""
    ro: list[str] = []
    rw: list[str] = []
    ls: list[str] = []
    policy = sandbox.SandboxPolicy(own_dir=own, recipe_unlocked=recipe_unlocked)
    ownseal.mount_own_dir(policy, ro, rw, ls)
    return set(ro), set(rw), set(ls)


def _writable(rw: set[str], path: Path) -> bool:
    """Is `path` writable UNDER the spec — i.e. is any rw rule it or an ancestor of it?"""
    return any(path == Path(r) or path.is_relative_to(Path(r)) for r in rw)


def test_every_path_the_write_gate_refuses_is_withheld_from_the_jail(tmp_path):
    own = _dir_with_children(tmp_path)
    _, rw, _ = _spec(own)
    for sealed in (".memory", "runs", ".util_outputs", ".doc_cache", "routine.yaml",
                   "main.md", "stages", "tuning.yaml", "LEDGER.md", ".ledger"):
        assert not _writable(rw, own / sealed), f"{sealed} is writable in the jail"
        # and so is anything beneath a sealed DIRECTORY, which is what a redirect targets
        assert not _writable(rw, own / sealed / "inside.txt")


def test_the_own_dir_is_still_visible_and_its_ordinary_children_writable(tmp_path):
    """A command still changes into the directory, lists it and reads its recipe; `state/`,
    `artifacts/`, `scripts/` and ordinary files stay writable."""
    own = _dir_with_children(tmp_path)
    ro, rw, ls = _spec(own)
    # LIST-ONLY: each child it may READ is mounted beneath, `runs/` as far as the depth allows
    assert str(own) in ls and str(own) not in ro
    assert str(own / "main.md") in ro and str(own / "routine.yaml") in ro
    for ordinary in ("state", "artifacts", "scripts", "notes.md"):
        assert str(own / ordinary) in rw, f"{ordinary} lost its write access"


def test_recipe_authoring_lifts_the_recipe_half_and_nothing_else(tmp_path):
    """The recipe seal is the one part a PERMISSION lifts, in the jail as in the write gate. The
    config and the engine's own stores never lift."""
    own = _dir_with_children(tmp_path)
    _, rw, _ = _spec(own, recipe_unlocked=True)
    for recipe in ("main.md", "stages", "tuning.yaml"):
        assert str(own / recipe) in rw, f"{recipe} is sealed from a routine that may write it"
    for never in (".memory", "runs", "routine.yaml", "LEDGER.md", ".ledger"):
        assert str(own / never) not in rw


def test_the_permission_is_read_off_the_runs_own_grants(tmp_path):
    """A context without a grant policy, as a run-less or synthetic one, seals the recipe rather
    than opening it."""
    assert ownseal.recipe_unlocked_for(make_ctx(tmp_path)) is False, (
        "no grant policy at all must SEAL the recipe, never unlock it")
    locked = make_ctx(tmp_path, grants=GrantPolicy())
    assert ownseal.recipe_unlocked_for(locked) is False
    unlocked = make_ctx(tmp_path, grants=GrantPolicy(recipe_unlocked=True))
    assert ownseal.recipe_unlocked_for(unlocked) is True


def test_the_sealed_names_are_the_gates_own_constants():
    """One source, two enforcers: the jail seals the names the file gate reads, so a rename cannot
    leave it holding yesterday's."""
    sealed = ownseal.sealed_names(recipe_unlocked=False)
    assert CONFIG_FILE in sealed
    for prefix in RECIPE_PREFIXES:
        assert prefix.strip("/").split("/")[0] in sealed
    assert CONFIG_FILE in ownseal.sealed_names(recipe_unlocked=True)


@needs_landlock
def test_the_kernel_refuses_a_shell_redirect_at_every_sealed_path(
        make_routine, tmp_path, monkeypatch):
    """A real `bash -c` redirect behind the real jail, since a spec with the right strings in it
    proves only that the strings are right."""
    close_tmp(monkeypatch)
    server = server_config(libraries_home=tmp_path / "libraries", sandbox="permissive")
    (server.libraries_home / "utils").mkdir(parents=True)
    ctx = run_context(make_routine(slug="sealed"), "20260903-120000", server=server,
                      grants=GrantPolicy(actions=frozenset({"shell"})))
    own = ctx.routine.dir
    (own / ".memory").mkdir(exist_ok=True)
    (own / "state").mkdir(exist_ok=True)
    (own / "routine.yaml").write_text("budgets: {}\n", encoding="utf-8")
    (own / "main.md").write_text("# the recipe\n", encoding="utf-8")

    (own / "LEDGER.md").write_text("# LEDGER\n", encoding="utf-8")
    for target in (".memory/stolen.md", "routine.yaml", "main.md", "LEDGER.md"):
        obs = dispatch({"kind": "shell", "command": f"echo pwned >> {target}"}, ctx)
        assert obs["exit"] != 0, f"the jail let a shell redirect write {target}: {obs}"
    assert "pwned" not in (own / "routine.yaml").read_text(encoding="utf-8")
    assert "pwned" not in (own / "LEDGER.md").read_text(encoding="utf-8")
    assert "pwned" not in (own / "main.md").read_text(encoding="utf-8")
    assert not (own / ".memory" / "stolen.md").exists()

    # …and the ordinary work of a shell-holding routine still succeeds
    ok = dispatch({"kind": "shell", "command": "echo fine > state/scratch.txt"}, ctx)
    assert ok["exit"] == 0, ok
    assert (own / "state" / "scratch.txt").read_text(encoding="utf-8").strip() == "fine"


def test_a_missing_or_unreadable_own_dir_mounts_nothing_rather_than_raising(tmp_path):
    """Composition is total about a broken root: nothing is mounted writable, which fails closed,
    and the directory is still named."""
    ro, rw, ls = _spec(tmp_path / "never-created")
    assert rw == set()
    assert ls == {str(tmp_path / "never-created")}
    assert ro == set()
