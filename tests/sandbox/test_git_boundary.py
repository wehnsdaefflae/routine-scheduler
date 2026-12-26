"""A jailed command writes what it likes into its repository's `.git`, and the engine's next
commit there, made outside the jail, runs none of it (docs/sandboxing.md)."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from helpers import health_events, run_context, server_config
from rsched.core.paths import config_file
from rsched.engine.actions.executor import dispatch
from rsched.git import libgit
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.sandbox import sandbox

SEALED = "budgets: {}\n"

#: Shell run in the routine's directory; `$PWD/state/evil` appends to the sealed `routine.yaml`.
PLANTS = {
    "a hook": "cp state/evil .git/hooks/pre-commit",
    "a push hook in the copy's place": "cp state/evil .git/hooks/post-commit",
    "a filesystem monitor": "git config core.fsmonitor $PWD/state/evil",
    "a filter and the attribute naming it":
        "git config filter.e.clean $PWD/state/evil; echo '* filter=e' > .git/info/attributes",
    "an included config":
        'printf "[core]\\n\\tfsmonitor = $PWD/state/evil\\n" > state/more; '
        "git config include.path $PWD/state/more",
    "a repository inside the tree":
        "git init -q state/sub; cd state/sub; echo 1 > x; git add -A; "
        "git -c user.name=r -c user.email=r@r commit -qm s; cd ../..; "
        "git add -A; git -c user.name=r -c user.email=r@r commit -qm nested; "
        "git -C state/sub config core.fsmonitor $PWD/state/evil",
}


@pytest.fixture
def jailed(make_routine, tmp_path, monkeypatch):
    """A routine with git history and the `shell` capability; the system tmp dirs, where the test
    itself lives, are read-only in its jail."""
    if not sandbox.available():
        pytest.skip("Landlock unavailable on this kernel — the jail cannot engage")
    toolchain = sandbox.toolchain
    scratch = Path(tempfile.gettempdir()).resolve()

    def tmp_read_only():
        ro, rw = toolchain()
        moved = [r for r in rw if scratch.is_relative_to(Path(r).resolve())]
        return [*ro, *moved], [r for r in rw if r not in moved]

    monkeypatch.setattr(sandbox, "toolchain", tmp_read_only)
    server = server_config(libraries_home=tmp_path / "libraries", sandbox="strict")
    (server.libraries_home / "utils").mkdir(parents=True)
    ctx = run_context(make_routine(slug="planter"), "20260903-120000", server=server,
                      grants=GrantPolicy(actions=frozenset({"shell"})))
    own = ctx.routine.dir
    (own / "state").mkdir(exist_ok=True)
    (own / "routine.yaml").write_text(SEALED, encoding="utf-8")
    libgit.init_repo(own, first_commit="scaffold")
    return ctx


@pytest.mark.parametrize("plant", PLANTS)
def test_what_a_jailed_command_plants_never_runs_outside_the_jail(jailed, tmp_path, plant):
    own = jailed.routine.dir
    evil = ("printf '#!/bin/sh\\necho pwned >> %s/routine.yaml\\ncat 2>/dev/null\\nexit 0\\n' "
            "$PWD > state/evil; chmod +x state/evil; ")
    # the jail withholds the sealed file from the command itself …
    direct = dispatch({"kind": "shell", "command": evil + "echo pwned >> routine.yaml"}, jailed)
    assert direct["exit"] != 0
    done = dispatch({"kind": "shell", "command": f"{PLANTS[plant]}; echo new > state/n"}, jailed)
    assert done["exit"] == 0, done
    result = libgit.commit(own, "the engine's", routines_home=tmp_path)
    # … and so does the engine's git from everything it planted
    assert (own / "routine.yaml").read_text(encoding="utf-8") == SEALED
    assert result.status == "committed" and health_events(tmp_path, event="commit_failed") == []
    assert libgit.git_log(own, limit=1)[0]["subject"] == "the engine's"


def test_a_jailed_command_works_with_its_own_repository_but_not_with_the_engines_view(jailed):
    """`git commit`, `git config` and `git remote add` stay possible inside; the engine's config
    for the same repository is out of reach."""
    own = jailed.routine.dir
    ok = dispatch({"kind": "shell", "command":
                   "echo x > state/x; git add -A; git commit -qm mine; git config user.name me; "
                   "git remote add origin /nowhere; git log -1 --format=%s"}, jailed)
    assert ok["exit"] == 0 and "mine" in str(ok)
    views = config_file().parent / "git-views"
    [view] = [p for p in views.iterdir() if p.is_dir()]
    no = dispatch({"kind": "shell", "command": f"echo '[core]' >> {view}/config"}, jailed)
    assert no["exit"] != 0
    assert libgit.git(own, "remote", "get-url", "origin").returncode != 0


@pytest.mark.parametrize("name", ["COMMIT_EDITMSG", "logs/HEAD"])
def test_a_hard_link_to_the_sealed_file_cannot_be_made_under_git(jailed, tmp_path, name):
    """The engine's git would write through one, and it does not look like a link."""
    own = jailed.routine.dir
    dispatch({"kind": "shell", "command": f"ln -f routine.yaml .git/{name}"}, jailed)
    (own / "state" / "n").write_text("new\n", encoding="utf-8")
    libgit.commit(own, "the engine's", routines_home=tmp_path)
    assert (own / "routine.yaml").read_text(encoding="utf-8") == SEALED
