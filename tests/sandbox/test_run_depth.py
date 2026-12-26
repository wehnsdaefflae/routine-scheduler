"""How much run history a run may read is one boundary with two enforcers: the jail refuses what the
action gate refuses, and the run is told what it may read and where the boundary does not bind."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from helpers import run_context, server_config
from jail_builders import close_tmp, needs_landlock
from rsched.engine.actions.executor import dispatch
from rsched.permissions import rundepth
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.sandbox import landlock, ownseal, sandbox
from rsched.sandbox.jailnotes import jail_notes

OLD, MID, NEW = "20260101-000000", "20260102-000000", "20260103-000000"
CURRENT = "20260104-000000"


def _tree(tmp_path: Path, *runs: str) -> Path:
    own = tmp_path / "a-routine"
    for name in ("state", ".memory"):
        (own / name).mkdir(parents=True, exist_ok=True)
    for ts in runs:
        (own / "runs" / ts).mkdir(parents=True)
        (own / "runs" / ts / "status.json").write_text(f'{{"run": "{ts}"}}', encoding="utf-8")
    return own


def _scope(own: Path, depth: str, current: str = CURRENT) -> rundepth.Scope:
    return rundepth.Scope(root=own.resolve(), depth=depth, current=current)


# ---- which run dirs a depth admits -------------------------------------------------------


def test_last_admits_the_newest_prior_run_and_nothing_older(tmp_path):
    own = _tree(tmp_path, OLD, MID, NEW, CURRENT)
    scope = _scope(own, "last")
    assert [p.name for p in rundepth.readable(scope)] == [NEW]
    assert rundepth.refused(scope) == [OLD, MID]
    assert rundepth.current_dir(scope) == own / "runs" / CURRENT


def test_all_admits_every_prior_run_and_none_refuses_them_all(tmp_path):
    own = _tree(tmp_path, OLD, MID, NEW, CURRENT)
    assert [p.name for p in rundepth.readable(_scope(own, "all"))] == [OLD, MID, NEW]
    assert rundepth.refused(_scope(own, "all")) == []
    assert rundepth.readable(_scope(own, "none")) == []
    assert rundepth.refused(_scope(own, "none")) == [OLD, MID, NEW]
    # …but the current run's own tree is readable at EVERY depth: the engine points the model
    # there after compaction, and a child's workspace lives under runs/<ts>/sub/<n>/.
    assert rundepth.current_dir(_scope(own, "none")) == own / "runs" / CURRENT


def test_the_last_depth_is_computed_by_one_function_for_both_enforcers(tmp_path):
    """`last_prior` is what the action gate and the jail both read, so neither can serve a run the
    other refuses."""
    own = _tree(tmp_path, OLD, MID, CURRENT)
    runs = own / "runs"
    assert rundepth.last_prior(runs, CURRENT) == MID
    # whichever run is CURRENT is excluded, and the newest of the rest is "last" — run dir
    # names are timestamps, so sorted order IS chronological order
    assert rundepth.last_prior(runs, MID) == CURRENT
    assert rundepth.last_prior(runs / "nope", CURRENT) is None   # total about a missing tree
    assert rundepth.last_prior(_tree(tmp_path / "fresh") / "runs", CURRENT) is None


def test_a_first_run_refuses_nothing_and_says_nothing(tmp_path):
    """No previous runs is the common case on a fresh routine: the boundary withholds nothing,
    so the observation must carry no field about it (no noise where there is no cost)."""
    own = _tree(tmp_path, CURRENT)
    scope = _scope(own, "last")
    assert rundepth.readable(scope) == [] and rundepth.refused(scope) == []
    assert rundepth.note(scope) == {}


# ---- the jail mount -----------------------------------------------------------------------


def _mounts(own: Path, scope) -> tuple[set[str], set[str], set[str]]:
    ro: list[str] = []
    rw: list[str] = []
    ls: list[str] = []
    ownseal.mount_own_dir(sandbox.SandboxPolicy(own_dir=own, run_depth=scope), ro, rw, ls)
    return set(ro), set(rw), set(ls)


def _granted(rules: set[str], path: Path) -> bool:
    """Is `path` covered by any rule in `rules` — at it, or beneath it?"""
    return any(path == Path(r) or path.is_relative_to(Path(r)) for r in rules)


def test_the_jail_mounts_only_the_run_dirs_the_depth_allows(tmp_path):
    own = _tree(tmp_path, OLD, MID, NEW, CURRENT)
    ro, rw, ls = _mounts(own, _scope(own, "last"))
    runs = own / "runs"
    # the own dir is LIST-ONLY: a command still cds into it and lists it…
    assert str(own) in ls
    # …but it is NOT readable wholesale
    assert not _granted(ro, own / "runs" / OLD / "status.json")
    assert not _granted(ro, own / "runs" / MID / "status.json")
    assert not _granted(rw, own / "runs" / OLD / "status.json")
    # the permitted prior run and the current run ARE readable
    assert _granted(ro, runs / NEW / "status.json")
    assert _granted(ro, runs / CURRENT / "status.json")
    # and nothing else about reading the routine dir changed
    assert _granted(ro, own / "state") and _granted(ro, own / ".memory")


def test_depth_all_mounts_every_prior_run(tmp_path):
    own = _tree(tmp_path, OLD, MID, CURRENT)
    ro, _rw, ls = _mounts(own, _scope(own, "all"))
    assert str(own) in ls
    for ts in (OLD, MID, CURRENT):
        assert _granted(ro, own / "runs" / ts / "status.json"), ts


def test_depth_none_mounts_no_prior_run_but_keeps_the_current_one(tmp_path):
    """A child run has no run history: its context is its brief. Its own workspace lies under the
    current run and stays reachable."""
    own = _tree(tmp_path, OLD, CURRENT)
    ro, _rw, _ls = _mounts(own, _scope(own, "none"))
    assert not _granted(ro, own / "runs" / OLD / "status.json")
    assert _granted(ro, own / "runs" / CURRENT / "status.json")


def test_a_policy_without_a_run_falls_to_the_last_depth(tmp_path):
    """The daemon's admission jails are composed before a run exists and carry no depth; they get
    the closed `last` floor, never the whole tree."""
    own = _tree(tmp_path, OLD, MID, NEW)
    ro, _rw, ls = _mounts(own, None)
    assert str(own) in ls
    assert _granted(ro, own / "runs" / NEW / "status.json")       # the last run only
    assert not _granted(ro, own / "runs" / OLD / "status.json")
    assert not _granted(ro, own / "runs" / MID / "status.json")


def test_wrap_drops_the_routine_dir_from_the_wholesale_roots_mount(tmp_path, monkeypatch):
    """Rights are additive downward, so a granted root EQUAL to the routine directory, which every
    child run holds, would undo the carve if it were also mounted readable."""
    own = _tree(tmp_path, OLD, NEW, CURRENT)
    (tmp_path / "lib" / "utils").mkdir(parents=True)
    policy = sandbox.SandboxPolicy(mode="permissive", read_roots=(own,), own_dir=own,
                                   run_depth=_scope(own, "last"))
    monkeypatch.setattr(landlock, "_abi", 4)
    spec = json.loads(sandbox.wrap(["/bin/true"], policy=policy,
                                   libraries_home=tmp_path / "lib", net=True,
                                   fs_roots=True, fs_paths=())[2])
    assert str(own) in spec["ls"]
    assert str(own) not in spec["ro"]
    assert not _granted(set(spec["ro"]), own / "runs" / OLD / "status.json")
    assert _granted(set(spec["ro"]), own / "runs" / NEW / "status.json")


# ---- what the run is TOLD ------------------------------------------------------------------


def test_the_refusal_teaches_what_the_cap_is_and_that_it_is_configurable(tmp_path):
    """A jailed command meets a bare kernel permission error, so the engine names the depth, what IS
    readable, and that the depth is the operator's setting."""
    own = _tree(tmp_path, OLD, MID, NEW, CURRENT)
    policy = sandbox.SandboxPolicy(own_dir=own, run_depth=_scope(own, "last"))
    note = jail_notes(policy)["run_depth"]
    assert note["depth"] == "last"
    assert note["refused_runs"] == 2
    assert note["readable_runs"] == sorted([NEW, CURRENT])
    text = note["note"]
    assert "last" in text and "capabilities.runs" in text
    assert "none | last | all" in text          # what the operator can set it to
    assert "ask_user" in text                   # and the route to a wider depth
    assert "always readable" in text            # the current run's own tree


def test_a_root_above_the_routine_dir_is_reported_not_quietly_untrue(tmp_path):
    """A granted root that CONTAINS the routine directory is mounted as one hierarchy, so the depth
    cannot bind inside it, and the run is told where it does not."""
    own = _tree(tmp_path, OLD, NEW, CURRENT)
    scope = _scope(own, "last")
    assert rundepth.uncarvable(scope, (tmp_path,)) == [str(tmp_path.resolve())]
    assert rundepth.uncarvable(scope, (own / "runs",)) == []       # the tree itself: not above
    assert rundepth.uncarvable(scope, (tmp_path / "elsewhere",)) == []
    policy = sandbox.SandboxPolicy(own_dir=own, read_roots=(tmp_path,), run_depth=scope)
    note = jail_notes(policy)["run_depth"]
    assert note["not_enforced_under"] == [str(tmp_path.resolve())]
    assert "does NOT bind" in note["note"]


def test_no_depth_scope_adds_no_field(tmp_path):
    """A policy with no run behind it (a `base_policy`: write_util selftests, the notify
    channel) mounts no routine dir, so there is nothing to say about run history."""
    assert jail_notes(sandbox.base_policy(SimpleNamespace(sandbox="permissive", vm_isolation="off"))) == {}


# ---- the kernel --------------------------------------------------------------------------


@needs_landlock
def test_a_jailed_command_handed_an_older_runs_path_is_refused_by_the_kernel(
        make_routine, tmp_path, monkeypatch):
    """By ABSOLUTE path. The run ids stay listable at every depth, so a glob that enumerates and
    then opens fails loudly at the open."""
    close_tmp(monkeypatch, readable=False)
    server = server_config(libraries_home=tmp_path / "libraries", sandbox="permissive")
    (server.libraries_home / "utils").mkdir(parents=True)
    ctx = run_context(make_routine(slug="capped"), CURRENT, server=server,
                      grants=GrantPolicy(actions=frozenset({"shell"}), run_history="last"))
    own = ctx.routine.dir
    for ts in (OLD, MID, NEW):
        (own / "runs" / ts).mkdir(parents=True, exist_ok=True)
        (own / "runs" / ts / "status.json").write_text(f'{{"run": "{ts}"}}', encoding="utf-8")
    (own / "runs" / CURRENT / "status.json").write_text('{"run": "current"}', encoding="utf-8")

    # refused: every run older than the depth allows, by ABSOLUTE path
    for ts in (OLD, MID):
        obs = dispatch({"kind": "shell",
                        "command": f"cat {own / 'runs' / ts / 'status.json'}"}, ctx)
        assert obs["exit"] != 0, f"the jail served runs/{ts}: {obs}"
        assert ts not in obs.get("stdout", "")

    # allowed: the last prior run (the depth's own promise) and this run's own tree
    for ts in (NEW, CURRENT):
        obs = dispatch({"kind": "shell",
                        "command": f"cat {own / 'runs' / ts / 'status.json'}"}, ctx)
        assert obs["exit"] == 0, obs
        assert "run" in obs["stdout"]

    obs = dispatch({"kind": "shell", "command": f"ls {own / 'runs'}"}, ctx)
    assert obs["exit"] == 0, obs
    for ts in (OLD, MID, NEW, CURRENT):
        assert ts in obs["stdout"]


def test_the_action_gate_and_the_jail_refuse_the_same_path(make_routine, tmp_path):
    """One depth, two enforcers: `read_file` and the jail disagree about nothing."""
    server = server_config(libraries_home=tmp_path / "libraries", sandbox="permissive")
    ctx = run_context(make_routine(slug="paired"), CURRENT, server=server,
                      grants=GrantPolicy(run_history="last"))
    own = ctx.routine.dir
    for ts in (OLD, NEW):
        (own / "runs" / ts).mkdir(parents=True, exist_ok=True)
        (own / "runs" / ts / "status.json").write_text("{}", encoding="utf-8")
    scope = rundepth.scope_for_ctx(ctx)
    assert scope is not None and scope.depth == "last" and scope.current == CURRENT

    refused_by_gate = rundepth.read_gate(ctx, (own / "runs" / OLD / "status.json").resolve())
    assert refused_by_gate and "last" in refused_by_gate
    assert rundepth.read_gate(ctx, (own / "runs" / NEW / "status.json").resolve()) is None
    # the jail says the same, directory for directory
    mounted = {p.name for p in rundepth.readable(scope)}
    assert NEW in mounted and OLD not in mounted
