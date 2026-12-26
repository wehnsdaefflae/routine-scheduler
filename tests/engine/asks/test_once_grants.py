"""`allow once` is one use, whichever action the use takes. A clause that never matches would leave
the grant armed for the whole run, and one that matches too much would spend it on nothing."""

from __future__ import annotations

import pytest

from request_loops import TS, once_loop
from rsched.engine.asks.grantoverlay import (
    _USES,
    DECISION_PHRASES,
    _once_match,
    apply_decision,
    consume_once_grants,
    spent_notice,
)
from rsched.engine.children.build import inheritable_resources
from rsched.permissions.entities import ONCE_CLASSES

SECRET = "secret:FOO_KEY"


def test_consume_once_spends_on_use_and_survives_gate_refusals():
    loop = once_loop({"util:discord"})
    # a user gate refused the call pre-execution — still armed
    assert consume_once_grants(loop, {"kind": "util", "name": "discord"},
                               {"kind": "util", "declined_secrets": ["X"]}) == set()
    # an unrelated action — still armed
    assert consume_once_grants(loop, {"kind": "read_file", "path": "state/x"}, {}) == set()
    assert "util:discord" in loop.ctx.granted_once
    # the real use spends it: gone from BOTH overlay sets, policy rebuilt without it
    spent = consume_once_grants(loop, {"kind": "util", "name": "discord"},
                                {"kind": "util", "name": "discord", "exit": 0})
    assert spent == {"util:discord"}
    assert loop.ctx.granted_once == set() and loop.ctx.granted_now == set()
    assert "discord" not in loop.grants.utils
    # the notice names the action that consumed the grant…
    notice = spent_notice(loop, spent, {"kind": "util", "name": "discord"}, {"exit": 0})
    assert "ONCE-GRANT SPENT" in notice and "util 'discord' call" in notice
    assert "whether or not" not in notice          # …and the caveat only where it applies


def test_once_match_covers_each_turn_action_class():
    ctx = once_loop(set()).ctx
    assert _once_match("action:shell", {"kind": "shell", "command": "ls"}, ctx)
    assert not _once_match("action:shell", {"kind": "write_util", "name": "x"}, ctx)
    assert _once_match("util:discord", {"kind": "util", "name": "discord"}, ctx)
    assert not _once_match("util:discord", {"kind": "util", "name": "other"}, ctx)
    # runs: spent by reading ANOTHER run's tree — never by the run's own
    assert _once_match("runs:last",
                       {"kind": "read_file", "path": "runs/20260101-000000/result.md"}, ctx)
    assert not _once_match("runs:last",
                           {"kind": "read_file", "path": f"runs/{TS}/state.json"}, ctx)
    assert not _once_match("runs:last", {"kind": "read_file", "path": "state/notes.md"}, ctx)


def test_apply_decision_allow_once_arms_once_classes_only():
    """An allow-once on a class outside `ONCE_CLASSES` grants nothing: it is never silently widened
    to allow-now, and a once-grant nothing can consume would hold for the whole run."""
    loop = once_loop(set())
    apply_decision(loop, ["connection:google"], "allow_once")
    assert loop.ctx.granted_now == set() and loop.ctx.granted_once == set()
    apply_decision(loop, ["util:discord"], "allow_once")
    assert loop.ctx.granted_now == {"util:discord"}
    assert loop.ctx.granted_once == {"util:discord"}
    apply_decision(loop, ["secret:FOO_KEY", "fs-write:/tmp/somewhere"], "allow_once")
    assert {"secret:FOO_KEY", "fs-write:/tmp/somewhere"} <= loop.ctx.granted_once


def _seed_util(home, name, docstring):
    d = home / "utils" / name
    d.mkdir(parents=True)
    (d / "main.py").write_text(f'"""{docstring}"""\n', encoding="utf-8")


def test_consume_once_secret_spent_only_by_a_declaring_util(tmp_path):
    """A once-granted secret is spent by the next util whose call tree declares it; a util that
    declares none neither receives nor spends it."""
    _seed_util(tmp_path, "withsec", "withsec — x\nusage: gu withsec\nsecrets: FOO_KEY\n")
    _seed_util(tmp_path, "nosec", "nosec — x\nusage: gu nosec\n")
    loop = once_loop({"secret:FOO_KEY"}, home=tmp_path)
    obs = {"kind": "util", "exit": 0}
    assert consume_once_grants(loop, {"kind": "util", "name": "nosec"}, obs) == set()
    assert "secret:FOO_KEY" in loop.ctx.granted_once
    spent = consume_once_grants(loop, {"kind": "util", "name": "withsec"}, obs)
    assert spent == {"secret:FOO_KEY"}
    assert loop.ctx.granted_now == set() and loop.ctx.granted_once == set()


@pytest.mark.parametrize("action", [
    {"kind": "edit_file", "path": "{root}/notes.md"},
    {"kind": "delete", "path": "{root}/old.md"},
    {"kind": "mkdir", "path": "{root}/new"},
    {"kind": "move", "src": "{root}/a.md", "dst": "state/a.md"},
    {"kind": "move", "src": "state/a.md", "dst": "{root}/a.md"},
])
def test_every_file_action_under_the_root_spends_an_fs_once_grant(tmp_path, action):
    """`allow once` on a write root is one action: a delete, a move out of or into it and a
    mkdir use the root as much as a write does, so none may leave the grant armed."""
    root = tmp_path / "proj"
    eid = f"fs-write:{root}"
    loop = once_loop({eid}, rdir=tmp_path / "routine")
    elsewhere = {k: v.replace("{root}", "state") for k, v in action.items()}
    assert consume_once_grants(loop, elsewhere, {}) == set()
    real = {k: v.replace("{root}", str(root)) for k, v in action.items()}
    assert consume_once_grants(loop, real, {}) == {eid}
    assert loop.ctx.granted_now == set()


def test_every_once_grantable_class_says_what_spends_it():
    """A class added to `ONCE_CLASSES` with no clause would arm a grant nothing ever revokes."""
    assert set(_USES) == ONCE_CLASSES


def test_child_inheritance_excludes_once_armed_resources():
    """A once-armed grant is narrower than the run, so it never reaches a child run, which would
    spend one action many times over."""
    granted = {"secret:FOO_KEY", "fs-read:/tmp/x", "util:discord"}
    assert inheritable_resources(granted, set()) == {"secret:FOO_KEY", "fs-read:/tmp/x"}
    assert inheritable_resources(granted, {"secret:FOO_KEY"}) == {"fs-read:/tmp/x"}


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
    loop = once_loop({"action:revise_util", "action:write_util"})
    obs = {"kind": "write_util", "name": "x", "created": created, "selftest_ok": True}
    assert _spends(loop, {"kind": "write_util", "name": "x"}, obs) == {spent}


@pytest.mark.parametrize("obs", [
    {"edit_failed": True, "reason": "anchor not found"},
    {"header_ok": False, "problems": ["no tags"]},
    {"pending_approval": True, "qid": "q-1"},
    {"declined": True}])
def test_a_refused_util_write_spends_neither_half(obs):
    """Nothing reached the library, so the grant is still there for the corrected call."""
    loop = once_loop({"action:revise_util", "action:write_util"})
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
    loop = once_loop({"action:write_recipe"}, rdir=tmp_path)
    real = {k: v.replace("{own}", str(tmp_path)) for k, v in action.items()}
    assert _spends(loop, real, {}) == {"action:write_recipe"}


@pytest.mark.parametrize("action", [
    {"kind": "write_file", "path": "state/main.md"},
    {"kind": "write_file", "path": "/elsewhere/main.md"},
    {"kind": "read_file", "path": "main.md"}])
def test_other_file_actions_leave_a_recipe_once_grant(tmp_path, action):
    loop = once_loop({"action:write_recipe"}, rdir=tmp_path)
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
    loop = once_loop({SECRET}, rdir=routine)
    assert _spends(loop, {"kind": "script", "name": "tidy"}, {"exit": 0}) == set()
    assert _spends(loop, {"kind": "script", "name": "fetch"},
                   {"pending_secrets": ["FOO_KEY"]}) == set()
    assert _spends(loop, {"kind": "script", "name": "fetch"}, {"exit": 0}) == {SECRET}


def test_a_script_riding_a_write_spends_like_one_of_its_own(routine):
    """`then_script` runs behind the same gates, so its use counts — only when it ran."""
    loop = once_loop({SECRET}, rdir=routine)
    write = {"kind": "write_file", "path": "state/x", "then_script": ["fetch"]}
    assert _spends(loop, write, {"then_script_skipped": "the write did not land"}) == set()
    assert _spends(loop, write, {"then_script": {"kind": "script", "exit": 0}}) == {SECRET}


@pytest.mark.parametrize("kind", ["util", "script", "shell"])
def test_every_jailed_command_spends_a_folder_once_grant(tmp_path, kind):
    """The jail mounts the granted folders whole for a util, a script and a shell command alike, so
    any of them uses the grant."""
    eid = f"fs-write:{tmp_path / 'proj'}"
    loop = once_loop({eid}, rdir=tmp_path)
    assert _spends(loop, {"kind": kind, "name": "tidy"}, {"exit": 0}) == {eid}


def test_a_relative_path_found_in_the_granted_folder_spends_it(tmp_path):
    """A relative path the routine's dir does not hold resolves into the root that does."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "notes.md").write_text("x", encoding="utf-8")
    eid = f"fs-write:{root}"
    loop = once_loop({eid}, rdir=tmp_path / "r")
    assert _spends(loop, {"kind": "edit_file", "path": "notes.md"}, {}) == {eid}


@pytest.mark.parametrize("kind", ["util", "script", "shell"])
def test_the_next_command_of_any_kind_ends_a_run_history_once_grant(tmp_path, kind):
    """The jail opens the permitted run directories to every command, and which command read one
    is out of the engine's sight: `once` is the next command, never the rest of the run."""
    loop = once_loop({"runs:all"}, rdir=tmp_path)
    call = {"kind": kind, "name": "tidy"}
    assert _spends(loop, call, {"declined": True}) == set()
    assert _spends(loop, call, {"exit": 0}) == {"runs:all"}


def test_a_run_read_by_its_absolute_path_ends_the_grant_too(tmp_path):
    loop = once_loop({"runs:all"}, rdir=tmp_path)
    own = {"kind": "read_file", "path": f"{tmp_path}/runs/{TS}/state.json"}
    other = {"kind": "read_file", "path": f"{tmp_path}/runs/20260101-000000/result.md"}
    assert _spends(loop, own, {}) == set()
    assert _spends(loop, other, {}) == {"runs:all"}


@pytest.mark.parametrize(("name", "refused", "done"), [
    ("write_util", {"created": True, "selftest_ok": False}, {"created": True, "selftest_ok": True}),
    ("revise_util", {"created": False, "selftest_ok": False},
     {"created": False, "selftest_ok": True}),
    ("write_rule", {"lint_ok": False}, {"written": True}),
    ("write_rule", {"edit_failed": True}, {"written": True}),
    ("remove_util", {"callers": ["other"]}, {"removed": True}),
    ("detach", {"rejected": True}, {"taskid": "t1"})])
def test_a_call_that_changed_nothing_leaves_the_grant_for_the_corrected_one(name, refused, done):
    """A selftest or a lint that fails wrote nothing: asking the person again for the fix would
    make one `allow once` cost two answers."""
    eid = f"action:{name}"
    loop = once_loop({eid})
    call = {"kind": "write_util" if name == "revise_util" else name, "name": "x"}
    assert _spends(loop, call, refused) == set()
    assert _spends(loop, call, done) == {eid}


@pytest.mark.parametrize("eid", ["runs:all", "fs-write:{root}/proj", "action:write_recipe"])
def test_the_notice_says_a_command_ends_the_grant_whether_or_not_it_used_it(tmp_path, eid):
    eid = eid.format(root=tmp_path)
    loop, call = once_loop({eid}, rdir=tmp_path), {"kind": "shell", "command": "date"}
    notice = spent_notice(loop, _spends(loop, call, {"exit": 0}), call, {"exit": 0})
    assert "consumed by this shell command" in notice and "whether or not it used it" in notice


def test_the_notice_names_the_riding_script_that_spent_the_grant(routine):
    loop = once_loop({SECRET}, rdir=routine)
    write = {"kind": "write_file", "path": "state/x", "then_script": ["fetch"]}
    obs = {"then_script": {"kind": "script", "exit": 0}}
    notice = spent_notice(loop, _spends(loop, write, obs), write, obs)
    assert "consumed by this script 'fetch' call" in notice and "write_file" not in notice


def test_what_the_run_is_told_covers_every_kind_of_once_grant():
    """A run plans its next action on this sentence, so each class whose use the engine cannot
    see is named with what ends it."""
    told = DECISION_PHRASES["allow_once"]
    for word in ("secret", "folder", "runs", "recipe", "ANY util, script or shell command"):
        assert word in told
