"""`allow once` is one use, whichever action the use takes: a revision, a recipe write, a script
handed a secret. A clause that never matches would leave the grant armed for the whole run."""

from __future__ import annotations

import pytest

from request_loops import _once_loop
from rsched.engine.asks.grantoverlay import consume_once_grants

SECRET = "secret:FOO_KEY"


def _spends(loop, action, obs) -> set[str]:
    loop.ctx.depth = 0                               # a top-level run: its scripts are its own
    spent = consume_once_grants(loop, action, obs)
    assert not spent & loop.ctx.granted_now          # what is spent is revoked
    return spent


@pytest.mark.parametrize(("created", "spent"), [
    (False, "action:revise_util"), (True, "action:write_util")])
def test_a_util_write_spends_the_half_it_used(created, spent):
    """`write_util` is one kind and two capabilities: a revision spends the grant to revise and
    leaves the one to create, and the other way round."""
    loop = _once_loop({"action:revise_util", "action:write_util"})
    obs = {"kind": "write_util", "name": "x", "created": created, "selftest_ok": True}
    assert _spends(loop, {"kind": "write_util", "name": "x"}, obs) == {spent}


@pytest.mark.parametrize("obs", [
    {"edit_failed": True, "reason": "anchor not found"},
    {"header_ok": False, "problems": ["no tags"]},
    {"pending_approval": True, "qid": "q-1"},
    {"declined": True}])
def test_a_refused_util_write_spends_neither_half(obs):
    """Nothing reached the library, so the grant is still there for the corrected call."""
    loop = _once_loop({"action:revise_util", "action:write_util"})
    assert _spends(loop, {"kind": "write_util", "name": "x"}, obs) == set()


@pytest.mark.parametrize("action", [
    {"kind": "write_file", "path": "main.md"},
    {"kind": "edit_file", "path": "./stages/gather.md"},
    {"kind": "write_file", "path": "{own}/main.md"},
    {"kind": "edit_file", "path": "state/../main.md"},
    {"kind": "delete", "path": "stages/old.md"},
    {"kind": "move", "src": "state/draft.md", "dst": "stages/draft.md"},
    {"kind": "mkdir", "path": "stages"},
    {"kind": "util", "name": "whatever"},
    {"kind": "script", "name": "tidy"},
    {"kind": "shell", "command": "sed -i s/a/b/ main.md"}])
def test_a_recipe_once_grant_is_spent_by_a_recipe_write(tmp_path, action):
    """A file action on the recipe uses it, and so does any jailed command: the jail mounts an
    unlocked recipe writable, and what a command writes there is out of the engine's sight."""
    loop = _once_loop({"action:write_recipe"}, rdir=tmp_path)
    real = {k: v.replace("{own}", str(tmp_path)) for k, v in action.items()}
    assert _spends(loop, real, {}) == {"action:write_recipe"}


@pytest.mark.parametrize("action", [
    {"kind": "write_file", "path": "state/main.md"},
    {"kind": "write_file", "path": "/elsewhere/main.md"},
    {"kind": "read_file", "path": "main.md"}])
def test_other_file_actions_leave_a_recipe_once_grant(tmp_path, action):
    loop = _once_loop({"action:write_recipe"}, rdir=tmp_path)
    assert _spends(loop, action, {}) == set()


@pytest.fixture
def routine(tmp_path):
    scripts = tmp_path / "r" / "scripts"
    scripts.mkdir(parents=True)
    for name, secrets in (("fetch", "FOO_KEY"), ("tidy", "(none)")):
        (scripts / f"{name}.py").write_text(
            f'"""{name} — x\n\nusage: {name}\nsecrets: {secrets}\n"""\n', encoding="utf-8")
    return tmp_path / "r"


def test_a_secret_is_spent_by_the_script_that_receives_it(routine):
    """The script gate asks for a secret with the same `allow once` a util's does."""
    loop = _once_loop({SECRET}, rdir=routine)
    assert _spends(loop, {"kind": "script", "name": "tidy"}, {"exit": 0}) == set()
    assert _spends(loop, {"kind": "script", "name": "fetch"},
                   {"pending_secrets": ["FOO_KEY"]}) == set()
    assert _spends(loop, {"kind": "script", "name": "fetch"}, {"exit": 0}) == {SECRET}


def test_a_script_riding_a_write_spends_like_one_of_its_own(routine):
    """`then_script` runs behind the same gates, so its use counts — only when it ran."""
    loop = _once_loop({SECRET}, rdir=routine)
    write = {"kind": "write_file", "path": "state/x", "then_script": ["fetch"]}
    assert _spends(loop, write, {"then_script_skipped": "the write did not land"}) == set()
    assert _spends(loop, write, {"then_script": {"kind": "script", "exit": 0}}) == {SECRET}


@pytest.mark.parametrize("kind", ["script", "shell"])
def test_every_jailed_command_spends_a_folder_once_grant(tmp_path, kind):
    """A script and a shell command get the granted folders mounted exactly as a util does."""
    eid = f"fs-write:{tmp_path / 'proj'}"
    loop = _once_loop({eid}, rdir=tmp_path)
    assert _spends(loop, {"kind": kind, "name": "tidy"}, {"exit": 0}) == {eid}


def test_a_relative_path_found_in_the_granted_folder_spends_it(tmp_path):
    """A relative path the routine's dir does not hold resolves into the root that does."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "notes.md").write_text("x", encoding="utf-8")
    eid = f"fs-write:{root}"
    loop = _once_loop({eid}, rdir=tmp_path / "r")
    assert _spends(loop, {"kind": "edit_file", "path": "notes.md"}, {}) == {eid}
