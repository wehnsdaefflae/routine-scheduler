"""What the action gate refuses and says: a denial names the permission that covers the call and the way
to ask for it, and what no permission opens is refused whoever asks.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from grant_builders import AUTHORING, COMMUNICATION, REVISION, SIGNAL_DOC, permission_library
from rsched.engine.actions.validate import validate_action
from rsched.permissions.declarations import read_library_requires
from rsched.permissions.grantpolicy import REQUEST_ROUTE_MARK, GrantPolicy, load_policy

SHIPPED = Path(__file__).resolve().parents[2] / "library-seed" / "permissions"


def test_detach_is_structural_and_its_denial_says_so(tmp_path):
    """No permission grants detach; a root conversation gets it at setup. A denial that named a
    permission would send the run after a switch that does not exist."""
    none = load_policy(tmp_path, [], {})
    denial = none.deny({"kind": "detach", "prompt": "scrape"})
    assert "starts a detached task" in denial        # a "job" is the job layer's word
    assert denial and "only in a root conversation" in denial and "permission" not in denial


def test_deny_names_the_covering_permission(tmp_path):
    home = permission_library(tmp_path, {"util-authoring": AUTHORING, "messaging-discord": COMMUNICATION})
    policy = load_policy(home, [], {})
    denial = policy.deny({"kind": "write_util", "name": "x", "content": "y"})
    assert denial and "util-authoring" in denial and "ask_user" in denial
    denial_util = policy.deny({"kind": "util", "name": "discord", "args": ["send", "hi"]})
    assert denial_util and "messaging-discord" in denial_util and "reserved" in denial_util
    # ungated capabilities pass silently
    assert policy.deny({"kind": "util", "name": "websearch"}) is None
    assert policy.deny({"kind": "read_file", "path": "LEDGER.md"}) is None


def _shipped() -> list[tuple[str, str]]:
    """(permission doc, entity) for every means the shipped library guards."""
    return [(slug, f"{'action' if cls == 'actions' else 'util'}:{name}")
            for slug, needs in sorted(read_library_requires(SHIPPED).items())
            for cls in ("actions", "utils") for name in needs.get(cls, [])]


def _call(entity: str) -> dict:
    """The action that would use `entity`."""
    cls, _, name = entity.partition(":")
    if cls == "action":
        return {"kind": name, "name": "new-thing", "command": "ls", "content": "x"}
    util, _, verb = name.partition(":")
    return {"kind": "util", "name": util, "args": [verb or "go", "x"]}


@pytest.mark.parametrize(("doc", "entity"), _shipped())
def test_each_means_a_shipped_permission_guards_is_refused_by_that_name(doc, entity):
    """`shell` only behind `shell`, `write_rule` only behind rule-authoring, sending on a channel
    only behind its messaging-* doc: without the capability the gate refuses and names the
    permission to ask for, and with it the same call passes."""
    cls, _, name = entity.partition(":")
    without = load_policy(SHIPPED, [], {}).deny(_call(entity))
    assert without is not None and doc in without, without
    held = load_policy(SHIPPED, [doc], {f"{cls}s": [name]})
    assert held.deny(_call(entity)) is None


def test_the_shipped_permissions_guard_the_kinds_nobody_may_hold_by_default():
    """The list above is read from the library, so a doc losing its `requires:` would drop its
    own case: these are the ones that must stay."""
    guarded = dict(map(reversed, _shipped()))
    assert guarded["action:shell"] == "shell"
    assert guarded["action:write_rule"] == "rule-authoring"
    assert guarded["action:remove_util"] == "util-removal"
    assert {e: d for e, d in guarded.items() if d.startswith("messaging-")} == {
        f"util:{channel}:send": f"messaging-{channel}"
        for channel in ("discord", "signal", "telegram", "whatsapp", "zulip")}


def test_a_childs_denial_names_the_child_run_and_its_parent(tmp_path):
    """A child runs with capabilities OFF by design, so its denial names the child run and
    routes to the parent: blaming the routine would mislead a parent that DOES hold it."""
    home = permission_library(tmp_path, {"util-authoring": AUTHORING})
    base = load_policy(home, [], {})
    child = replace(base, is_child=True)
    d_child = child.deny({"kind": "write_util", "name": "x", "content": "y"})
    assert d_child and "this child run" in d_child and "PARENT" in d_child
    assert "this routine's capabilities" not in d_child
    # a normal root policy keeps the routine-scoped wording + the ask_user route
    d_routine = base.deny({"kind": "write_util", "name": "x", "content": "y"})
    assert d_routine and "this routine's capabilities" in d_routine and "ask_user" in d_routine


def test_deny_gates_previous_runs_but_not_the_live_run():
    none = GrantPolicy(current_run_ts="20260712-090000")
    denial = none.deny({"kind": "read_file", "path": "runs/20260101-000000/result.md"})
    assert denial and "not readable in this scope" in denial
    # the live run's own tree (archived history) stays readable — the engine points there
    assert none.deny({"kind": "read_file",
                      "path": "runs/20260712-090000/history/INDEX.md"}) is None
    # runs/ is never writable, not even with full history access
    full = GrantPolicy(run_history="all")
    assert full.deny({"kind": "read_file", "path": "runs/20260101-000000/result.md"}) is None
    w = full.deny({"kind": "write_file", "path": "runs/20260101-000000/x.md", "content": "x"})
    assert w and "read-only" in w
    # a batched read is gated per path — one gated entry denies the whole action
    batched = none.deny({"kind": "read_file",
                         "paths": ["state/a.md", "runs/20260101-000000/result.md"]})
    assert batched and "not readable in this scope" in batched
    assert none.deny({"kind": "read_file", "paths": ["state/a.md", "LEDGER.md"]}) is None


def test_deny_gates_edit_file_like_write_file():
    none = GrantPolicy()
    denial = none.deny({"kind": "edit_file", "path": "main.md", "anchor": "a", "replacement": "b"})
    assert denial and "recipe-authoring" in denial
    w = none.deny({"kind": "edit_file", "path": "runs/20260101-000000/x.md", "anchor": "a"})
    assert w and "read-only" in w
    assert none.deny({"kind": "edit_file", "path": "state/notes.md", "anchor": "a"}) is None


def test_deny_blocks_own_recipe_and_config_writes():
    """Own recipe writes (main.md, stages, tuning.yaml) need the `write_recipe` capability, held
    through recipe-authoring: a write root over the routine dir says "may write files here", not
    "may reword its own task". routine.yaml is config, denied for EVERYONE."""
    none = GrantPolicy()
    for path in ("main.md", "stages/collect.md", "./main.md", "tuning.yaml"):
        denial = none.deny({"kind": "write_file", "path": path, "content": "x"})
        assert denial and "recipe-authoring" in denial, path
        assert none.deny({"kind": "read_file", "path": path}) is None, path
    # routine.yaml is CONFIG, not recipe: its denial is absolute and names no permission,
    # because no capability unlocks it — not recipe-authoring, not admin
    cfg_denial = none.deny({"kind": "write_file", "path": "routine.yaml", "content": "x"})
    assert cfg_denial and "recipe-authoring" not in cfg_denial
    assert "would change routine config" in cfg_denial
    assert none.deny({"kind": "read_file", "path": "routine.yaml"}) is None
    # instruction.md is a seed the wizard consumes, no recipe file — writes are open
    assert none.deny({"kind": "write_file", "path": "instruction.md", "content": "x"}) is None
    # non-recipe writes stay open
    assert none.deny({"kind": "write_file", "path": "state/notes.md", "content": "x"}) is None
    assert none.deny({"kind": "write_file", "path": "LEDGER.md", "content": "x"}) is None
    unlocked = GrantPolicy(recipe_unlocked=True)
    assert unlocked.deny({"kind": "write_file", "path": "main.md", "content": "x"}) is None
    assert unlocked.deny({"kind": "write_file", "path": "tuning.yaml", "content": "x"}) is None
    # …but routine.yaml stays denied even when the recipe is unlocked (config ≠ recipe)
    assert unlocked.deny({"kind": "write_file", "path": "routine.yaml", "content": "x"}) is not None


def test_the_recipe_denial_names_the_request_route_once():
    """The request route is a whole sentence of its own, so a refusal that leads into it says
    "request it" once, not "or request it: If it is essential, request it: ..."."""
    denial = GrantPolicy().deny({"kind": "edit_file", "path": "stages/collect.md"})
    assert denial is not None and denial.count("request it:") == 1
    assert f'{REQUEST_ROUTE_MARK} "action:write_recipe"' in denial
    assert "(or a report). If it is essential" in denial


def test_validate_action_carries_capability_denials():
    """The capability check rides the same retry cycle as the workflow allowlist; finish is
    always permitted and grants=None means unrestricted."""
    policy = GrantPolicy(active=("messaging-discord",),
                         gated_utils={"discord": ("messaging-discord",)},
                         kind_sources={"write_util": ("util-authoring",)})
    wu = {"say": "s", "kind": "write_util", "name": "x", "content": "# script"}
    problems = validate_action(wu, grants=policy)
    assert len(problems) == 1 and "util-authoring" in problems[0]
    problems2 = validate_action({"say": "s", "kind": "util", "name": "discord"}, grants=policy)
    assert len(problems2) == 1 and "messaging-discord" in problems2[0]
    fin = {"say": "s", "kind": "finish", "status": "ok", "summary": "d"}
    assert validate_action(fin, grants=policy) == []
    assert validate_action(wu, grants=None) == []
    # the workflow allowlist still wins first — its message names the permitted kinds
    problems3 = validate_action(wu, allowed_kinds={"read_file"}, grants=policy)
    assert len(problems3) == 1 and "not available" in problems3[0]


def test_memory_and_script_kinds_are_base_kinds():
    """No routine can work without the notebook and its own scripts, so they are no switches:
    an empty policy allows all three kinds."""
    none = GrantPolicy()
    assert none.deny({"kind": "memory_write", "name": "x"}) is None
    assert none.deny({"kind": "memory_read", "name": "x"}) is None
    assert none.allows_kind("script")
    assert not none.allows_kind("shell")               # …while a real switch stays off


def test_admin_lifts_capability_gating_only(tmp_path):
    """An admin conversation leg lifts CAPABILITY gating (gated kinds, reserved utils,
    previous-run read depth) but leaves every STRUCTURAL / ownership gate in force."""
    # A stock (no-capability) policy denies gated kinds + reserved utils; its admin twin allows.
    lib = permission_library(tmp_path, {"util-authoring": AUTHORING, "messaging-discord": COMMUNICATION})
    base = load_policy(lib, [], None, current_run_ts="20260712-090000")
    admin = load_policy(lib, [], None, current_run_ts="20260712-090000", admin=True)

    # capability gates: OFF for base, LIFTED for admin
    assert not base.allows_kind("write_util") and admin.allows_kind("write_util")
    assert base.deny({"kind": "write_util", "name": "x", "content": "y"})
    assert admin.deny({"kind": "write_util", "name": "x", "content": "y"}) is None
    assert base.deny({"kind": "util", "name": "discord", "args": ["send", "hi"]})
    assert admin.deny({"kind": "util", "name": "discord", "args": ["send", "hi"]}) is None
    # previous-run READ depth: a routine floors at 'last', so deny() passes the read for
    # base too (depth enforcement lives in `rundepth.read_gate`); only a scope
    # WITHOUT history — a child — still refuses here, and admin lifts even that
    child = replace(base, run_history="none")
    assert child.deny({"kind": "read_file", "path": "runs/20260101-000000/result.md"})
    assert base.deny({"kind": "read_file", "path": "runs/20260101-000000/result.md"}) is None
    assert admin.deny({"kind": "read_file", "path": "runs/20260101-000000/result.md"}) is None

    # STRUCTURAL gates STILL apply under admin — these are NOT capabilities:
    #  - runs/ stays engine-owned / write-protected
    w = admin.deny({"kind": "write_file", "path": "runs/20260101-000000/x.md", "content": "x"})
    assert w and "read-only" in w
    #  - the routine's own recipe stays sealed (admin ≠ recipe_unlocked)
    r = admin.deny({"kind": "write_file", "path": "main.md", "content": "x"})
    assert r and "recipe-authoring" in r
    #  - routine.yaml config is the user's, denied for everyone including admin
    c = admin.deny({"kind": "write_file", "path": "routine.yaml", "content": "x"})
    assert c is not None


def _write_util(name: str) -> dict:
    return {"kind": "write_util", "name": name, "content": "x"}


def test_write_util_splits_create_from_revise(tmp_path):
    """One action kind, two permissions: the engine decides which act this is from whether
    the target already exists, so the model never has to know before it looks."""
    home = permission_library(tmp_path, {"util-authoring": AUTHORING, "util-revision": REVISION})
    creator = load_policy(home, ["util-authoring"], {"actions": ["write_util"]})
    reviser = load_policy(home, ["util-revision"], {"actions": ["revise_util"]})
    # the catalog is empty here, so every name reads as NEW
    assert creator.deny(_write_util("brand-new")) is None
    denial = reviser.deny(_write_util("brand-new"))
    assert denial and "CREATION" in denial and "util-authoring" in denial
    # both halves held → neither branch can refuse
    both = load_policy(home, ["util-authoring", "util-revision"],
                       {"actions": ["write_util", "revise_util"]})
    assert both.deny(_write_util("brand-new")) is None
    # neither half → the kind is off entirely
    assert load_policy(home, [], {}).deny(_write_util("brand-new"))


def test_write_util_revise_branch_uses_the_live_catalog(tmp_path):
    """An EXISTING name is a revision, so the create-only holder is refused and the
    revise-only holder is allowed — the mirror image of the create case."""
    home = permission_library(tmp_path, {"util-authoring": AUTHORING, "util-revision": REVISION})
    (home.parent / "utils" / "existing").mkdir(parents=True)
    (home.parent / "utils" / "existing" / "main.py").write_text(
        '"""does a thing.\n\ntags: a, b, c\nsecrets: (none)\ncalls: (none)\nnet: none\nfs: roots\n'
        'usage: gu existing\n"""\n', encoding="utf-8")
    creator = load_policy(home, ["util-authoring"], {"actions": ["write_util"]})
    reviser = load_policy(home, ["util-revision"], {"actions": ["revise_util"]})
    denial = creator.deny(_write_util("existing"))
    assert denial and "REVISION" in denial and "util-revision" in denial
    assert reviser.deny(_write_util("existing")) is None
    # …and the create-only holder can still create
    assert creator.deny(_write_util("not-there-yet")) is None


def test_a_half_granted_for_the_run_still_tells_create_from_revise(tmp_path):
    """The split reads the LIVE catalog, whatever the policy held when it was loaded: a routine
    holding neither half that is granted creation for the run must not revise an existing util
    under it, because the handler asks nobody after `deny` when `confirm` is `creations`."""
    home = permission_library(tmp_path, {"util-authoring": AUTHORING, "util-revision": REVISION})
    (home.parent / "utils" / "existing").mkdir(parents=True)
    (home.parent / "utils" / "existing" / "main.py").write_text('"""does a thing."""\n',
                                                                encoding="utf-8")
    neither = load_policy(home, [], {"confirm": "creations"})
    denial = neither.deny(_write_util("existing"))
    assert denial and "REVISION" in denial and '"action:revise_util"' in denial
    creation_for_the_run = neither.with_overlay({"action:write_util"}, set())
    refused = creation_for_the_run.deny(_write_util("existing"))
    assert refused and "REVISION" in refused, "a creation grant must not revise"
    assert creation_for_the_run.deny(_write_util("brand-new")) is None
    # a util created mid-run is a revision the next time it is written
    (home.parent / "utils" / "brand-new").mkdir()
    (home.parent / "utils" / "brand-new" / "main.py").write_text('"""new."""\n',
                                                                 encoding="utf-8")
    assert creation_for_the_run.deny(_write_util("brand-new"))


def test_util_grant_can_be_scoped_to_one_verb(tmp_path):
    """`signal:read` grants exactly that subcommand — a read-only channel is not a write one."""
    home = permission_library(tmp_path, {"messaging-signal": SIGNAL_DOC})
    ro = load_policy(home, ["messaging-signal"], {"utils": ["signal:read"]})
    assert ro.deny({"kind": "util", "name": "signal", "args": ["read", "--limit", "5"]}) is None
    denial = ro.deny({"kind": "util", "name": "signal", "args": ["send", "hi"]})
    assert denial and "read" in denial and "signal" in denial
    # a call with no verb at all cannot be matched against the scope → refused
    assert ro.deny({"kind": "util", "name": "signal", "args": []})
    # the bare grant still covers every verb
    full = load_policy(home, ["messaging-signal"], {"utils": ["signal"]})
    assert full.deny({"kind": "util", "name": "signal", "args": ["send", "hi"]}) is None


def test_a_doc_reserving_one_verb_gates_that_verb_and_nothing_else(tmp_path):
    """Reading a channel needs its credential, sending needs the permission; a doc naming only
    the verb must still gate it, since missing it fails open."""
    verb_only = permission_library(tmp_path, {"send": SIGNAL_DOC.replace("utils: [signal]",
                                                                        "utils: [signal:send]")})
    pol = load_policy(verb_only, [], {})
    assert "signal" not in pol.gated_utils and pol.gated_verbs == {"signal": {"send": ("send",)}}
    denial = pol.deny({"kind": "util", "name": "signal", "args": ["send", "hi"]})
    assert denial and "signal send" in denial and "send" in denial
    assert pol.deny({"kind": "util", "name": "signal", "args": ["read"]}) is None
    # the verb grant opens exactly the reserved verb
    granted = load_policy(verb_only, ["send"], {"utils": ["signal:send"]})
    assert granted.deny({"kind": "util", "name": "signal", "args": ["send", "hi"]}) is None
